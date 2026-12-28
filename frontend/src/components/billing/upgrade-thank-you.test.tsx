import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { UpgradeThankYou } from "@/components/billing/upgrade-thank-you";
import { WaveRenderer } from "distortion-waves";

/* Safari can hand out a WebGL2 context that is already lost: it makes no
   shaders, programs or buffers, and every call on it is a no-op. */
function lostContext() {
  const noop = () => undefined;
  return new Proxy(
    {
      VERTEX_SHADER: 0x8b31,
      FRAGMENT_SHADER: 0x8b30,
      isContextLost: () => true,
      createShader: () => null,
      // Like Safari: a null shader is a TypeError, not a no-op.
      shaderSource: (shader: unknown) => {
        if (!shader) throw new TypeError("Argument 1 ('shader') to shaderSource must be an instance of WebGLShader");
      },
      createProgram: () => null,
      createBuffer: () => null,
      createTexture: () => null,
      createFramebuffer: () => null,
      getParameter: () => 0,
    } as Record<string | symbol, unknown>,
    { get: (target, key) => (key in target ? target[key] : noop) },
  );
}

let getContext: ReturnType<typeof vi.fn>;

beforeEach(() => {
  getContext = vi.fn((type: string) => (type === "webgl2" ? lostContext() : null));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(getContext as never);
  // jsdom has no ResizeObserver.
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("uploads all four corners in triangle strip order for the full-screen passes", () => {
  const bufferData = vi.fn();
  getContext.mockReturnValue(Object.assign(lostContext(), {
    isContextLost: () => false,
    createProgram: () => ({}),
    createShader: () => ({}),
    createBuffer: () => ({}),
    getShaderParameter: () => true,
    getProgramParameter: () => true,
    bufferData,
  }));

  const renderer = new WaveRenderer(document.createElement("canvas"), { alpha: true });
  expect(renderer.ok).toBe(true);
  expect(bufferData.mock.calls[0][1]).toEqual(new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]));
  renderer.dispose();
});

describe("a lost WebGL context", () => {
  it("leaves the renderer not ok instead of throwing", () => {
    let renderer: WaveRenderer | undefined;
    expect(() => {
      renderer = new WaveRenderer(document.createElement("canvas"), { alpha: true });
    }).not.toThrow();
    expect(renderer?.ok).toBe(false);
    expect(renderer?.lost).toBe(true);
    expect(() => renderer?.dispose()).not.toThrow();
  });

  it("still shows the upgrade thank-you, without retrying the renderer", async () => {
    const errors: unknown[] = [];
    const onError = (e: ErrorEvent) => errors.push(e.error);
    vi.useFakeTimers();
    window.addEventListener("error", onError);
    try {
      render(
        <UpgradeThankYou active planName="Pro" minutes="10 hours" resolution="720p" onClose={() => {}}>
          <div>plan card</div>
        </UpgradeThankYou>,
      );
      await act(async () => { await vi.dynamicImportSettled(); });
      // Advance past the reveal and any delayed retry after context loss.
      await act(async () => { await vi.advanceTimersByTimeAsync(700); });
      await act(async () => { await vi.advanceTimersByTimeAsync(900); });
      expect(screen.getByRole("status")).toHaveTextContent("Pro");
      expect(errors).toEqual([]);
      expect(getContext.mock.calls.filter(([type]) => type === "webgl2")).toHaveLength(1);
    } finally {
      vi.useRealTimers();
      window.removeEventListener("error", onError);
    }
  });
});

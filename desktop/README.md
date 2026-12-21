# SupoClip Desktop

SupoClip opens directly to your hosted account or sign-in form. Docker and API keys are only needed for local processing. Use **Workspace → Switch Workspace** to change modes or manage local services. Each workspace has its own sign-in session.

The desktop client bundles the same React components as the web app for sign-in, creation, library, clips, editing, analytics and settings. Navigation and assets load from the installer. Your account, projects and video processing still require a connection to your selected service. External pages such as checkout open in your browser.

Use **Ctrl+O** to select a video, **Ctrl+N** for Create and **Ctrl+L** for Library. Use Command instead of Ctrl on macOS. Click the workspace name in the title bar to change services.

## Run locally

1. Install and start Docker Desktop in Linux container mode, or Docker Engine with Compose 2.17+ on Linux. Use a local Docker context. Allow room for the images, build cache and your videos. Leave loopback ports 13107 and 18000 free. On Linux, unlock a desktop keyring.
2. Click **Cloud** in the title bar to open local setup. It checks Docker, the system keychain, the two ports and free disk space, and shows how to fix each problem. It checks again when you return to the window.
3. Enter your AssemblyAI key and one OpenAI, Google, Anthropic or OpenRouter key. Both providers bill your own accounts: audio goes to AssemblyAI, transcripts to the AI provider. AI edit in the clip studio needs an Anthropic key.
4. The app creates private configuration, builds CPU images, starts the database, queue, API, workers and web app, and waits for health checks. Each step shows its progress, and a failed step says what to try next. Create a separate local account on first use. The first build requires internet access and may take several minutes.

Provider and service credentials are encrypted in the app data directory with Electron safeStorage. Docker administrators can inspect container environments. Keep that directory and your OS keychain intact to retain access to your local database and encrypted settings. Anyone on the same machine can reach the loopback services.

The services restart with Docker until you stop them. Closing the window or switching to hosted leaves processing running. Wait for jobs to finish before choosing **Stop services** or replacing keys. Stopping preserves named volumes. For startup problems inspect the **supoclip-desktop** project in Docker. Check free disk space and memory if a build fails.

## Develop and package

From this directory with Node 24, pnpm 12 and Git available, run:

```sh
pnpm --dir ../frontend install --frozen-lockfile
pnpm install --frozen-lockfile
pnpm test
pnpm start
```

Run `pnpm run dist` on the target OS to build an NSIS installer, DMG or AppImage in `dist/`. The manual **Desktop installers** workflow builds all three. These are development builds unless signing and macOS notarization credentials are supplied. There is no automatic updater.

Packaging copies tracked application inputs into the installer. Stage new source files before packaging. For a local test installer, use `pnpm run dist:dev`. This and development startup also include new, nonignored source modules and migrations. The installer bundles the build inputs so end users need neither Git nor Node. Existing Docker images are reused until the bundled inputs change.

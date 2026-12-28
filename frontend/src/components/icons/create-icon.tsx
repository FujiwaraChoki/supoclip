import type { ComponentType, ReactNode, SVGProps } from "react";

export type IconProps = Omit<SVGProps<SVGSVGElement>, "children"> & {
  /** Width and height, for the rare place that doesn't size with a class. */
  size?: number;
  /** Use the more detailed drawing, for 20px and up. Icons without one look the same either way. */
  large?: boolean;
};

export type Icon = ComponentType<IconProps>;

/** An icon from its 16px drawing, and its 20px one where the two differ. Hidden from screen readers unless labelled. */
export function createIcon(name: string, small: ReactNode, detailed?: ReactNode): Icon {
  function SupoIcon({ size = 24, large, ...props }: IconProps) {
    const labelled = props["aria-label"] || props["aria-labelledby"] || props.role;
    const box = large && detailed ? 20 : 16;
    return (
      <svg
        xmlns="http://www.w3.org/2000/svg"
        width={size}
        height={size}
        viewBox={`0 0 ${box} ${box}`}
        fill="none"
        data-icon={name}
        aria-hidden={labelled ? undefined : true}
        {...props}
      >
        {box === 20 ? detailed : small}
      </svg>
    );
  }
  SupoIcon.displayName = name;
  return SupoIcon;
}

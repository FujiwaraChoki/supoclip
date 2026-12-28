/**
 * Soft Cut, SupoClip's own icons: solid rounded shapes in the current text colour, usually with
 * one lighter piece behind. Off states turn the lighter tone with a slash across.
 * Drawn on a 16px grid; the main ones also have a 20px drawing (pass `large`).
 */
import { createIcon } from "./create-icon";

export type { Icon, IconProps } from "./create-icon";

export const AddBRollIcon = /* @__PURE__ */ createIcon("add-broll", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 3.5H13.5M2.5 8H5.5M2.5 12.5H5.5"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M11.4 7.9V14.1M8.3 11H14.5"/></>);

export const AlertIcon = /* @__PURE__ */ createIcon("alert", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM6.95 4.95A1.05 1.05 0 0 1 8 3.9L8 3.9A1.05 1.05 0 0 1 9.05 4.95L9.05 7.95A1.05 1.05 0 0 1 8 9L8 9A1.05 1.05 0 0 1 6.95 7.95ZM6.85 11.2a1.15 1.15 0 1 0 2.3 0a1.15 1.15 0 1 0 -2.3 0Z"/>);

export const AlignIcon = /* @__PURE__ */ createIcon("align", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5 8H11"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 3.5H13.5M2.5 12.5H13.5"/></>);

export const AnalyticsIcon = /* @__PURE__ */ createIcon(
  "analytics",
  <><g opacity=".46"><path fill="currentColor" d="M1 8A2 2 0 0 1 3 6L3 6A2 2 0 0 1 5 8L5 13A2 2 0 0 1 3 15L3 15A2 2 0 0 1 1 13Z"/><path fill="currentColor" d="M11 11A2 2 0 0 1 13 9L13 9A2 2 0 0 1 15 11L15 13A2 2 0 0 1 13 15L13 15A2 2 0 0 1 11 13Z"/></g><path fill="currentColor" d="M6 3A2 2 0 0 1 8 1L8 1A2 2 0 0 1 10 3L10 13A2 2 0 0 1 8 15L8 15A2 2 0 0 1 6 13Z"/></>,
  <><g opacity=".46"><path fill="currentColor" d="M1.5 10A2.5 2.5 0 0 1 4 7.5L4 7.5A2.5 2.5 0 0 1 6.5 10L6.5 16A2.5 2.5 0 0 1 4 18.5L4 18.5A2.5 2.5 0 0 1 1.5 16Z"/><path fill="currentColor" d="M13.5 13.5A2.5 2.5 0 0 1 16 11L16 11A2.5 2.5 0 0 1 18.5 13.5L18.5 16A2.5 2.5 0 0 1 16 18.5L16 18.5A2.5 2.5 0 0 1 13.5 16Z"/></g><path fill="currentColor" d="M7.5 4A2.5 2.5 0 0 1 10 1.5L10 1.5A2.5 2.5 0 0 1 12.5 4L12.5 16A2.5 2.5 0 0 1 10 18.5L10 18.5A2.5 2.5 0 0 1 7.5 16Z"/></>,
);

export const AnnounceIcon = /* @__PURE__ */ createIcon("announce", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5 11.5V13.75M14.6 5.9V8.6"/></g><path fill="currentColor" d="M0.75 6.8A1.8 1.8 0 0 1 2.55 5L4.92 5A0.3 0.3 0 0 0 5.07 4.96L10.62 1.89A1.2 1.2 0 0 1 12.4 2.94L12.4 11.62A1.2 1.2 0 0 1 10.65 12.69L5.07 9.78A0.3 0.3 0 0 0 4.93 9.75L2.55 9.75A1.8 1.8 0 0 1 0.75 7.95Z"/></>);

export const ArrowLeftIcon = /* @__PURE__ */ createIcon("arrow-left", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M13.25 8H3M7.25 3.75L3 8 7.25 12.25"/>);

export const ArrowRightIcon = /* @__PURE__ */ createIcon("arrow-right", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.75 8H13M8.75 3.75L13 8 8.75 12.25"/>);

export const ArrowUpIcon = /* @__PURE__ */ createIcon("arrow-up", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M8 13.25V3M3.75 7.25L8 3 12.25 7.25"/>);

export const AttachIcon = /* @__PURE__ */ createIcon("attach", <><g opacity=".46"><path fill="currentColor" d="M3.75 1H8.75A2.75 2.75 0 0 1 11.5 3.75V6.13A4.9 4.9 0 0 0 7.57 14.5H3.75A2.75 2.75 0 0 1 1 11.75V3.75A2.75 2.75 0 0 1 3.75 1Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round" d="M11.2 8.3V14.1M8.3 11.2H14.1"/></>);

export const AudioIcon = /* @__PURE__ */ createIcon("audio", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M5 5V11M11 3.5V12.5"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M2 7V9M8 2V14M14 6.5V9.5"/></>);

export const BadgeCheckIcon = /* @__PURE__ */ createIcon("badge-check", <path fill="currentColor" fillRule="evenodd" d="M5.51 1.99A2.62 2.62 0 0 1 10.49 1.99A2.62 2.62 0 0 1 14.01 5.51A2.62 2.62 0 0 1 14.01 10.49A2.62 2.62 0 0 1 10.49 14.01A2.62 2.62 0 0 1 5.51 14.01A2.62 2.62 0 0 1 1.99 10.49A2.62 2.62 0 0 1 1.99 5.51A2.62 2.62 0 0 1 5.51 1.99ZM4.87 8.24A0.85 0.85 0 0 0 4.89 9.44L6.92 11.38A0.3 0.3 0 0 0 7.35 11.36L11.19 7.13A0.85 0.85 0 0 0 11.14 5.93L11.06 5.87A0.85 0.85 0 0 0 9.86 5.92L7.26 8.78A0.3 0.3 0 0 1 6.83 8.8L6.14 8.14A0.85 0.85 0 0 0 4.93 8.16Z"/>);

export const BadgePercentIcon = /* @__PURE__ */ createIcon("badge-percent", <path fill="currentColor" fillRule="evenodd" d="M5.51 1.99A2.62 2.62 0 0 1 10.49 1.99A2.62 2.62 0 0 1 14.01 5.51A2.62 2.62 0 0 1 14.01 10.49A2.62 2.62 0 0 1 10.49 14.01A2.62 2.62 0 0 1 5.51 14.01A2.62 2.62 0 0 1 1.99 10.49A2.62 2.62 0 0 1 1.99 5.51A2.62 2.62 0 0 1 5.51 1.99ZM5.64 10.63A0.75 0.75 0 0 0 6.7 10.59L10.48 6.49A0.75 0.75 0 0 0 10.44 5.43L10.36 5.37A0.75 0.75 0 0 0 9.3 5.41L5.52 9.51A0.75 0.75 0 0 0 5.56 10.57ZM4.6 5.9a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0ZM9 10.1a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0Z"/>);

export const BankIcon = /* @__PURE__ */ createIcon("bank", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" d="M3.9 8.4V11.4M8 8.4V11.4M12.1 8.4V11.4"/></g><path fill="currentColor" d="M7.56 0.15A0.9 0.9 0 0 1 8.44 0.15L15.29 4.04A0.9 0.9 0 0 1 15.75 4.82L15.75 5.7A0.9 0.9 0 0 1 14.85 6.6L1.15 6.6A0.9 0.9 0 0 1 0.25 5.7L0.25 4.82A0.9 0.9 0 0 1 0.71 4.04Z"/><path fill="currentColor" d="M0.75 13.8A1.2 1.2 0 0 1 1.95 12.6L14.05 12.6A1.2 1.2 0 0 1 15.25 13.8L15.25 14A1.2 1.2 0 0 1 14.05 15.2L1.95 15.2A1.2 1.2 0 0 1 0.75 14Z"/></>);

export const BanknoteIcon = /* @__PURE__ */ createIcon("banknote", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M3.75 14H12.25"/></g><path fill="currentColor" fillRule="evenodd" d="M0.75 4.5A2.75 2.75 0 0 1 3.5 1.75L12.5 1.75A2.75 2.75 0 0 1 15.25 4.5L15.25 8.75A2.75 2.75 0 0 1 12.5 11.5L3.5 11.5A2.75 2.75 0 0 1 0.75 8.75ZM5.8 6.6a2.2 2.2 0 1 0 4.4 0a2.2 2.2 0 1 0 -4.4 0ZM2.85 6.6a0.85 0.85 0 1 0 1.7 0a0.85 0.85 0 1 0 -1.7 0ZM11.45 6.6a0.85 0.85 0 1 0 1.7 0a0.85 0.85 0 1 0 -1.7 0Z"/></>);

export const BoltIcon = /* @__PURE__ */ createIcon("bolt", <path fill="currentColor" d="M9.65 3.2A0.99 0.99 0 0 0 7.93 2.39L3.25 7.74A1 1 0 0 0 4 9.4L6.43 9.4A0.4 0.4 0 0 1 6.82 9.86L6.35 12.8A0.99 0.99 0 0 0 8.07 13.61L12.75 8.26A1 1 0 0 0 12 6.6L9.57 6.6A0.4 0.4 0 0 1 9.18 6.14Z"/>);

export const BookmarkIcon = /* @__PURE__ */ createIcon("bookmark", <path fill="currentColor" d="M2.75 4A3 3 0 0 1 5.75 1L10.25 1A3 3 0 0 1 13.25 4L13.25 13.73A1 1 0 0 1 11.64 14.53L8.48 12.12A0.8 0.8 0 0 0 7.52 12.12L4.36 14.53A1 1 0 0 1 2.75 13.73Z"/>);

export const BrushIcon = /* @__PURE__ */ createIcon("brush", <g transform="rotate(45 8 8)"><g opacity=".46"><path fill="currentColor" d="M6.47 -0.03A1.5 1.5 0 0 1 7.97 -1.6L8.03 -1.6A1.5 1.5 0 0 1 9.53 -0.03L9.31 4.71A0.2 0.2 0 0 1 9.11 4.9L6.89 4.9A0.2 0.2 0 0 1 6.69 4.71Z"/></g><path fill="currentColor" d="M3.7 7.2A1.3 1.3 0 0 1 5 5.9L11 5.9A1.3 1.3 0 0 1 12.3 7.2L12.3 8.3A0.2 0.2 0 0 1 12.1 8.5L3.9 8.5A0.2 0.2 0 0 1 3.7 8.3Z"/><path fill="currentColor" d="M3.7 9.9A0.2 0.2 0 0 1 3.9 9.7L12.1 9.7A0.2 0.2 0 0 1 12.3 9.9L12.3 12.2A1.9 1.9 0 0 1 10.4 14.1L5.6 14.1A1.9 1.9 0 0 1 3.7 12.2Z"/></g>);

export const CalendarIcon = /* @__PURE__ */ createIcon(
  "calendar",
  <><g opacity=".46"><path fill="currentColor" d="M1.5 4.75A2.75 2.75 0 0 1 4.25 2L11.75 2A2.75 2.75 0 0 1 14.5 4.75L14.5 7.5L1.5 7.5Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1.5 7A1 1 0 0 1 2.5 6L13.5 6A1 1 0 0 1 14.5 7L14.5 11.75A3.25 3.25 0 0 1 11.25 15L4.75 15A3.25 3.25 0 0 1 1.5 11.75ZM9 10.75a1.5 1.5 0 1 0 3 0a1.5 1.5 0 1 0 -3 0Z"/><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M5 1.75V3.25M11 1.75V3.25"/></>,
  <><g opacity=".46"><path fill="currentColor" d="M2 6A3.5 3.5 0 0 1 5.5 2.5L14.5 2.5A3.5 3.5 0 0 1 18 6L18 9.5L2 9.5Z"/></g><path fill="currentColor" fillRule="evenodd" d="M2 8.7A1.2 1.2 0 0 1 3.2 7.5L16.8 7.5A1.2 1.2 0 0 1 18 8.7L18 14.5A4 4 0 0 1 14 18.5L6 18.5A4 4 0 0 1 2 14.5ZM11.2 13.2a1.8 1.8 0 1 0 3.6 0a1.8 1.8 0 1 0 -3.6 0Z"/><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M6.4 2.25V4.25M13.6 2.25V4.25"/></>,
);

export const CaptionsIcon = /* @__PURE__ */ createIcon(
  "captions",
  <><path fill="currentColor" fillRule="evenodd" d="M1 5.5A3.5 3.5 0 0 1 4.5 2L11.5 2A3.5 3.5 0 0 1 15 5.5L15 10.5A3.5 3.5 0 0 1 11.5 14L4.5 14A3.5 3.5 0 0 1 1 10.5ZM3.5 10.12A1.12 1.12 0 0 1 4.62 9L7.88 9A1.12 1.12 0 0 1 9 10.12L9 10.13A1.12 1.12 0 0 1 7.88 11.25L4.62 11.25A1.12 1.12 0 0 1 3.5 10.13ZM10 10.12A1.12 1.12 0 0 1 11.12 9L11.63 9A1.12 1.12 0 0 1 12.75 10.12L12.75 10.13A1.12 1.12 0 0 1 11.63 11.25L11.12 11.25A1.12 1.12 0 0 1 10 10.13Z"/><g opacity=".46"><path fill="currentColor" d="M10 10.12A1.12 1.12 0 0 1 11.12 9L11.63 9A1.12 1.12 0 0 1 12.75 10.12L12.75 10.13A1.12 1.12 0 0 1 11.63 11.25L11.12 11.25A1.12 1.12 0 0 1 10 10.13Z"/></g></>,
  <><path fill="currentColor" fillRule="evenodd" d="M1.5 6.75A4.25 4.25 0 0 1 5.75 2.5L14.25 2.5A4.25 4.25 0 0 1 18.5 6.75L18.5 13.25A4.25 4.25 0 0 1 14.25 17.5L5.75 17.5A4.25 4.25 0 0 1 1.5 13.25ZM4.5 12.62A1.37 1.37 0 0 1 5.87 11.25L9.88 11.25A1.37 1.37 0 0 1 11.25 12.62L11.25 12.63A1.37 1.37 0 0 1 9.88 14L5.87 14A1.37 1.37 0 0 1 4.5 12.63ZM12.5 12.62A1.37 1.37 0 0 1 13.87 11.25L14.38 11.25A1.37 1.37 0 0 1 15.75 12.62L15.75 12.63A1.37 1.37 0 0 1 14.38 14L13.87 14A1.37 1.37 0 0 1 12.5 12.63Z"/><g opacity=".46"><path fill="currentColor" d="M12.5 12.62A1.37 1.37 0 0 1 13.87 11.25L14.38 11.25A1.37 1.37 0 0 1 15.75 12.62L15.75 12.63A1.37 1.37 0 0 1 14.38 14L13.87 14A1.37 1.37 0 0 1 12.5 12.63Z"/></g></>,
);

export const CaptionsOffIcon = /* @__PURE__ */ createIcon("captions-off", <><g opacity=".46"><path fill="currentColor" fillRule="evenodd" d="M1 5.5A3.5 3.5 0 0 1 4.5 2L11.5 2A3.5 3.5 0 0 1 15 5.5L15 10.5A3.5 3.5 0 0 1 11.5 14L4.5 14A3.5 3.5 0 0 1 1 10.5ZM3.5 10.12A1.12 1.12 0 0 1 4.62 9L7.88 9A1.12 1.12 0 0 1 9 10.12L9 10.13A1.12 1.12 0 0 1 7.88 11.25L4.62 11.25A1.12 1.12 0 0 1 3.5 10.13ZM10 10.12A1.12 1.12 0 0 1 11.12 9L11.63 9A1.12 1.12 0 0 1 12.75 10.12L12.75 10.13A1.12 1.12 0 0 1 11.63 11.25L11.12 11.25A1.12 1.12 0 0 1 10 10.13Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 13.5L13.5 2.5"/></>);

export const CardIcon = /* @__PURE__ */ createIcon("card", <><g opacity=".46"><path fill="currentColor" d="M0.75 4.8L15.25 4.8L15.25 8.4L0.75 8.4Z"/></g><path fill="currentColor" d="M0.75 3.75A1.5 1.5 0 0 1 2.25 2.25L13.75 2.25A1.5 1.5 0 0 1 15.25 3.75L15.25 5.25L0.75 5.25Z"/><path fill="currentColor" fillRule="evenodd" d="M0.75 7.9L15.25 7.9L15.25 10.82A2.92 2.92 0 0 1 12.32 13.75L3.67 13.75A2.92 2.92 0 0 1 0.75 10.82ZM3.4 10.85A0.85 0.85 0 0 1 4.25 10L5.75 10A0.85 0.85 0 0 1 6.6 10.85L6.6 10.85A0.85 0.85 0 0 1 5.75 11.7L4.25 11.7A0.85 0.85 0 0 1 3.4 10.85Z"/></>);

export const ChatIcon = /* @__PURE__ */ createIcon(
  "chat",
  <path fill="currentColor" fillRule="evenodd" d="M8.2 1C12.3 1 15 3.7 15 7.4S12 14 8 14C7.1 14 6.2 13.8 5.4 13.5L3 14.6C2.1 15 1.4 14.4 1.6 13.5L2.1 11.4C1.4 10.3 1 9.1 1 7.7 1 3.7 4.2 1 8.2 1ZM4.4 7.4a1.2 1.4 0 1 0 2.4 0a1.2 1.4 0 1 0 -2.4 0ZM9.2 7.2a1.2 1.4 0 1 0 2.4 0a1.2 1.4 0 1 0 -2.4 0Z"/>,
  <path fill="currentColor" fillRule="evenodd" d="M10.2 1.5C15.2 1.5 18.5 4.8 18.5 9.2S15 17.3 10 17.3C8.9 17.3 7.8 17.1 6.8 16.7L3.9 18.1C2.8 18.6 1.9 17.9 2.1 16.8L2.8 14.1C2 12.8 1.5 11.3 1.5 9.6 1.5 4.7 5.3 1.5 10.2 1.5ZM5.8 8.7a1.4 1.65 0 1 0 2.8 0a1.4 1.65 0 1 0 -2.8 0ZM11.5 8.5a1.4 1.65 0 1 0 2.8 0a1.4 1.65 0 1 0 -2.8 0ZM8.3 12.2C9.4 13.4 11.1 13.4 12.2 12.1L11.6 11.5C10.8 12.3 9.6 12.3 8.9 11.6Z"/>,
);

export const CheckIcon = /* @__PURE__ */ createIcon("check", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3 8.6L6.5 12 13 4.5"/>);

export const ChecklistIcon = /* @__PURE__ */ createIcon("checklist", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M9.5 4.25H14M9.5 11.75H14"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M1.75 4.4L3.4 6 6.5 2.5M1.75 11.9L3.4 13.5 6.5 10"/></>);

export const ChevronDownIcon = /* @__PURE__ */ createIcon("chevron-down", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4 6L8 10 12 6"/>);

export const ChevronLeftIcon = /* @__PURE__ */ createIcon("chevron-left", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M10 4L6 8 10 12"/>);

export const ChevronRightIcon = /* @__PURE__ */ createIcon("chevron-right", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M6 4L10 8 6 12"/>);

export const ChevronUpDownIcon = /* @__PURE__ */ createIcon("chevron-up-down", <><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5 6L8 3 11 6"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5 10L8 13 11 10"/></g></>);

export const ChevronUpIcon = /* @__PURE__ */ createIcon("chevron-up", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4 10L8 6 12 10"/>);

export const ClapperIcon = /* @__PURE__ */ createIcon("clapper", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M2.75 4.6L13 2.2"/></g><path fill="currentColor" d="M1.25 8A1 1 0 0 1 2.25 7L13.75 7A1 1 0 0 1 14.75 8L14.75 12A3 3 0 0 1 11.75 15L4.25 15A3 3 0 0 1 1.25 12Z"/></>);

export const ClipIcon = /* @__PURE__ */ createIcon(
  "clip",
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3.6 7.1H8M12.7 7.1H13.9M1.4 4.9a2.2 2.2 0 1 0 4.4 0a2.2 2.2 0 1 0 -4.4 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.75 10.35L12.9 2.2"/><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.1 11.9a2.2 2.2 0 1 0 4.4 0a2.2 2.2 0 1 0 -4.4 0Z"/></>,
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M4.5 8.9H10M15.9 8.9H17.4M1.75 6.15a2.75 2.75 0 1 0 5.5 0a2.75 2.75 0 1 0 -5.5 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M5.95 12.95L16.2 2.7"/><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M5.15 14.9a2.75 2.75 0 1 0 5.5 0a2.75 2.75 0 1 0 -5.5 0Z"/></>,
);

export const ClockIcon = /* @__PURE__ */ createIcon("clock", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM7.95 3.7A0.9 0.9 0 0 0 7.05 4.6L7.05 8.77A0.3 0.3 0 0 0 7.2 9.03L9.64 10.46A0.9 0.9 0 0 0 10.87 10.14L10.93 10.06A0.9 0.9 0 0 0 10.6 8.83L9.1 7.94A0.3 0.3 0 0 1 8.95 7.68L8.95 4.6A0.9 0.9 0 0 0 8.05 3.7Z"/>);

export const CloseIcon = /* @__PURE__ */ createIcon("close", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4 4L12 12M12 4L4 12"/>);

export const CloudIcon = /* @__PURE__ */ createIcon("cloud", <><path fill="currentColor" d="M0.8 9.6a3.9 3.9 0 1 0 7.8 0a3.9 3.9 0 1 0 -7.8 0Z"/><path fill="currentColor" d="M4.1 7a4.7 4.7 0 1 0 9.4 0a4.7 4.7 0 1 0 -9.4 0Z"/><path fill="currentColor" d="M8.9 10.3a3.2 3.2 0 1 0 6.4 0a3.2 3.2 0 1 0 -6.4 0Z"/><path fill="currentColor" d="M4.7 8L12.1 8L12.1 13.5L4.7 13.5Z"/></>);

export const CloudOffIcon = /* @__PURE__ */ createIcon("cloud-off", <><g opacity=".46"><path fill="currentColor" d="M0.8 9.6a3.9 3.9 0 1 0 7.8 0a3.9 3.9 0 1 0 -7.8 0ZM4.1 7a4.7 4.7 0 1 0 9.4 0a4.7 4.7 0 1 0 -9.4 0ZM8.9 10.3a3.2 3.2 0 1 0 6.4 0a3.2 3.2 0 1 0 -6.4 0ZM4.7 8L4.7 13.5L12.1 13.5L12.1 8Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 13.5L13.5 2.5"/></>);

export const CodeIcon = /* @__PURE__ */ createIcon("code", <><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.75 4L1.6 8 4.75 12M11.25 4L14.4 8 11.25 12"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M9.2 2.75L6.8 13.25"/></g></>);

export const CombineIcon = /* @__PURE__ */ createIcon("combine", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.25 12.75H3.25C6.5 12.75 5.75 8 9 8"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.25 3.25H3.25C6.5 3.25 5.75 8 9 8H13M10.25 4.75L13.5 8 10.25 11.25"/></>);

export const CopyIcon = /* @__PURE__ */ createIcon("copy", <><g opacity=".46"><path fill="currentColor" d="M5 3.5A2.5 2.5 0 0 1 7.5 1L12 1A3 3 0 0 1 15 4L15 8.5A2.5 2.5 0 0 1 12.5 11L10 11L10 6L5 6Z"/></g><path fill="currentColor" d="M1 8A3 3 0 0 1 4 5L8 5A3 3 0 0 1 11 8L11 12A3 3 0 0 1 8 15L4 15A3 3 0 0 1 1 12Z"/></>);

export const CropIcon = /* @__PURE__ */ createIcon("crop", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M1.5 4.5H9A2.5 2.5 0 0 1 11.5 7V14.5"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.5 1.5V9A2.5 2.5 0 0 0 7 11.5H14.5"/></>);

export const CrownIcon = /* @__PURE__ */ createIcon("crown", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3.6 14.1H12.4"/></g><path fill="currentColor" d="M0.93 5.18A1.1 1.1 0 0 1 2.61 4.04L4.64 5.37A0.4 0.4 0 0 0 5.21 5.22L7.04 1.93A1.1 1.1 0 0 1 8.96 1.93L10.79 5.22A0.4 0.4 0 0 0 11.36 5.37L13.39 4.04A1.1 1.1 0 0 1 15.07 5.18L13.98 10.52A1.1 1.1 0 0 1 12.9 11.4L3.1 11.4A1.1 1.1 0 0 1 2.02 10.52Z"/></>);

export const DollarIcon = /* @__PURE__ */ createIcon("dollar", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M8 1.25V14.75"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M12 5.2C11.6 3.8 10.1 3.1 8 3.1 5.6 3.1 4.1 4 4.1 5.6 4.1 9 12.1 7 12.1 10.4 12.1 12 10.4 12.9 8 12.9 5.8 12.9 4.3 12.2 3.9 10.8"/></>);

export const DownloadIcon = /* @__PURE__ */ createIcon(
  "download",
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M3.25 13.75H12.75"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M8 2.25V9.5M4.5 6.4L8 9.9 11.5 6.4"/></>,
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M4 17H16"/></g><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M10 3V11.9M5.7 8L10 12.3 14.3 8"/></>,
);

export const DriveIcon = /* @__PURE__ */ createIcon("drive", <><g opacity=".46"><path fill="currentColor" d="M3.02 3.04A2.2 2.2 0 0 1 5.12 1.5L10.88 1.5A2.2 2.2 0 0 1 12.98 3.04L15 9.5L1 9.5Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1 10.5A2.75 2.75 0 0 1 3.75 7.75L12.25 7.75A2.75 2.75 0 0 1 15 10.5L15 11.75A2.75 2.75 0 0 1 12.25 14.5L3.75 14.5A2.75 2.75 0 0 1 1 11.75ZM10.6 11.1a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0 -2.2 0Z"/></>);

export const EditIcon = /* @__PURE__ */ createIcon("edit", <g transform="rotate(45 8 8)"><g opacity=".46"><path fill="currentColor" d="M5.62 11.63A0.3 0.3 0 0 1 5.89 11.2L10.11 11.2A0.3 0.3 0 0 1 10.38 11.63L8.89 14.61A1 1 0 0 1 7.11 14.61Z"/></g><path fill="currentColor" d="M5.4 1.8A2 2 0 0 1 7.4 -0.2L8.6 -0.2A2 2 0 0 1 10.6 1.8L10.6 9.8A0.4 0.4 0 0 1 10.2 10.2L5.8 10.2A0.4 0.4 0 0 1 5.4 9.8Z"/></g>);

export const EnterIcon = /* @__PURE__ */ createIcon("enter", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M13 3.25V6.25A2.75 2.75 0 0 1 10.25 9H3.25M6.25 5.75L3 9 6.25 12.25"/>);

export const ErrorIcon = /* @__PURE__ */ createIcon("error", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM9.31 5.35A0.9 0.9 0 0 1 10.58 5.35L10.65 5.42A0.9 0.9 0 0 1 10.65 6.69L9.34 8L10.65 9.31A0.9 0.9 0 0 1 10.65 10.58L10.58 10.65A0.9 0.9 0 0 1 9.31 10.65L8 9.34L6.69 10.65A0.9 0.9 0 0 1 5.42 10.65L5.35 10.58A0.9 0.9 0 0 1 5.35 9.31L6.66 8L5.35 6.69A0.9 0.9 0 0 1 5.35 5.42L5.42 5.35A0.9 0.9 0 0 1 6.69 5.35L8 6.66Z"/>);

export const ExternalIcon = /* @__PURE__ */ createIcon("external", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.25 11.75L11.5 4.5M5.25 4.25H11.75V10.75"/>);

export const EyeIcon = /* @__PURE__ */ createIcon("eye", <><path fill="currentColor" fillRule="evenodd" d="M.9 9.1Q.4 8 .9 6.9C2.4 4 5 2.4 8 2.4S13.6 4 15.1 6.9Q15.6 8 15.1 9.1C13.6 12 11 13.6 8 13.6S2.4 12 .9 9.1ZM5.1 8a2.9 2.9 0 1 0 5.8 0a2.9 2.9 0 1 0 -5.8 0Z"/><g opacity=".46"><path fill="currentColor" d="M5.1 8a2.9 2.9 0 1 0 5.8 0a2.9 2.9 0 1 0 -5.8 0Z"/></g></>);

export const FaceIcon = /* @__PURE__ */ createIcon("face", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M1.75 5V4.5A2.75 2.75 0 0 1 4.5 1.75H5M11 1.75H11.5A2.75 2.75 0 0 1 14.25 4.5V5M14.25 11V11.5A2.75 2.75 0 0 1 11.5 14.25H11M5 14.25H4.5A2.75 2.75 0 0 1 1.75 11.5V11"/></g><path fill="currentColor" fillRule="evenodd" d="M3.9 8a4.1 4.1 0 1 0 8.2 0a4.1 4.1 0 1 0 -8.2 0ZM5.7 7.6a0.8 1 0 1 0 1.6 0a0.8 1 0 1 0 -1.6 0ZM8.7 7.6a0.8 1 0 1 0 1.6 0a0.8 1 0 1 0 -1.6 0Z"/></>);

export const FileIcon = /* @__PURE__ */ createIcon("file", <><g opacity=".46"><path fill="currentColor" d="M11.58 2.18A0.69 0.69 0 0 1 12.07 1L12.85 1A0.9 0.9 0 0 1 13.75 1.9L13.75 2.67A0.69 0.69 0 0 1 12.57 3.17Z"/></g><path fill="currentColor" fillRule="evenodd" d="M2.25 4A3 3 0 0 1 5.25 1L7.97 1A0.8 0.8 0 0 1 8.53 1.23L13.52 6.22A0.8 0.8 0 0 1 13.75 6.78L13.75 12A3 3 0 0 1 10.75 15L5.25 15A3 3 0 0 1 2.25 12ZM4.75 8.85A0.85 0.85 0 0 1 5.6 8L10.4 8A0.85 0.85 0 0 1 11.25 8.85L11.25 8.85A0.85 0.85 0 0 1 10.4 9.7L5.6 9.7A0.85 0.85 0 0 1 4.75 8.85ZM4.75 11.85A0.85 0.85 0 0 1 5.6 11L8.15 11A0.85 0.85 0 0 1 9 11.85L9 11.85A0.85 0.85 0 0 1 8.15 12.7L5.6 12.7A0.85 0.85 0 0 1 4.75 11.85Z"/></>);

export const FitIcon = /* @__PURE__ */ createIcon("fit", <><g opacity=".46"><path fill="currentColor" d="M5 7A2 2 0 0 1 7 5L9 5A2 2 0 0 1 11 7L11 9A2 2 0 0 1 9 11L7 11A2 2 0 0 1 5 9Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M1.75 5V4.5A2.75 2.75 0 0 1 4.5 1.75H5M11 1.75H11.5A2.75 2.75 0 0 1 14.25 4.5V5M14.25 11V11.5A2.75 2.75 0 0 1 11.5 14.25H11M5 14.25H4.5A2.75 2.75 0 0 1 1.75 11.5V11"/></>);

export const FlagIcon = /* @__PURE__ */ createIcon("flag", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3 2V14"/></g><path fill="currentColor" d="M3 2.75A1 1 0 0 1 4 1.75L12.15 1.75A1.2 1.2 0 0 1 13.12 3.65L11.94 5.28A0.8 0.8 0 0 0 11.94 6.22L13.12 7.85A1.2 1.2 0 0 1 12.15 9.75L4 9.75A1 1 0 0 1 3 8.75Z"/></>);

export const FlameIcon = /* @__PURE__ */ createIcon("flame", <><path fill="currentColor" fillRule="evenodd" d="M8.3.9C9 3.6 13.75 5.3 13.75 9.7 13.75 13 11.2 15.3 8 15.3S2.25 13 2.25 9.8C2.25 7.6 3.3 6 4.4 5.1 4.9 4.7 5.3 5 5.5 5.5 5.6 5.9 5.8 6.2 6.1 6.4 6 4.3 6.4 2.3 7.4 1 7.7.6 8.2.5 8.3.9ZM8 8.8C9.3 10 10.5 10.8 10.5 12.1A2.5 2.4 0 0 1 5.5 12.1C5.5 10.8 6.7 10 8 8.8Z"/><g opacity=".46"><path fill="currentColor" d="M8 8.8C9.3 10 10.5 10.8 10.5 12.1A2.5 2.4 0 0 1 5.5 12.1C5.5 10.8 6.7 10 8 8.8Z"/></g></>);

export const GameIcon = /* @__PURE__ */ createIcon("game", <path fill="currentColor" fillRule="evenodd" d="M0.5 7.9A4.9 4.9 0 0 1 5.4 3L10.6 3A4.9 4.9 0 0 1 15.5 7.9L15.5 8.1A4.9 4.9 0 0 1 10.6 13L5.4 13A4.9 4.9 0 0 1 0.5 8.1ZM4.2 6.5A0.7 0.7 0 0 1 4.9 5.8L5.1 5.8A0.7 0.7 0 0 1 5.8 6.5L5.8 7.2L6.5 7.2A0.7 0.7 0 0 1 7.2 7.9L7.2 8.1A0.7 0.7 0 0 1 6.5 8.8L5.8 8.8L5.8 9.5A0.7 0.7 0 0 1 5.1 10.2L4.9 10.2A0.7 0.7 0 0 1 4.2 9.5L4.2 8.8L3.5 8.8A0.7 0.7 0 0 1 2.8 8.1L2.8 7.9A0.7 0.7 0 0 1 3.5 7.2L4.2 7.2ZM9.05 9.3a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0ZM11.15 6.7a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0Z"/>);

export const GiftIcon = /* @__PURE__ */ createIcon("gift", <><g opacity=".46"><path fill="currentColor" d="M8 4.9C5.6 4.9 3 4.5 3 2.5 3 1.2 4 .5 5.1 .5 6.6 .5 7.6 1.8 8 3.6 8.4 1.8 9.4 .5 10.9 .5 12 .5 13 1.2 13 2.5 13 4.5 10.4 4.9 8 4.9Z"/></g><path fill="currentColor" d="M0.75 6.2A1.3 1.3 0 0 1 2.05 4.9L13.95 4.9A1.3 1.3 0 0 1 15.25 6.2L15.25 6.8A1.3 1.3 0 0 1 13.95 8.1L2.05 8.1A1.3 1.3 0 0 1 0.75 6.8Z"/><path fill="currentColor" d="M1.9 9.6A0.3 0.3 0 0 1 2.2 9.3L6.9 9.3A0.3 0.3 0 0 1 7.2 9.6L7.2 15A0.3 0.3 0 0 1 6.9 15.3L4.5 15.3A2.6 2.6 0 0 1 1.9 12.7Z"/><path fill="currentColor" d="M8.8 9.6A0.3 0.3 0 0 1 9.1 9.3L13.8 9.3A0.3 0.3 0 0 1 14.1 9.6L14.1 12.7A2.6 2.6 0 0 1 11.5 15.3L9.1 15.3A0.3 0.3 0 0 1 8.8 15Z"/></>);

export const GithubIcon = /* @__PURE__ */ createIcon("github", <path fill="currentColor" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/>);

export const HeartIcon = /* @__PURE__ */ createIcon("heart", <path fill="currentColor" d="M7.1 14C3.4 11.3 1 9 1 5.9 1 3.6 2.7 2 4.7 2 6.1 2 7.3 2.7 8 3.9 8.7 2.7 9.9 2 11.3 2 13.3 2 15 3.6 15 5.9 15 9 12.6 11.3 8.9 14Q8 14.6 7.1 14Z"/>);

export const HighlightIcon = /* @__PURE__ */ createIcon("highlight", <><g opacity=".46"><path fill="currentColor" d="M0.75 6.25A3.25 3.25 0 0 1 4 3L12 3A3.25 3.25 0 0 1 15.25 6.25L15.25 9.75A3.25 3.25 0 0 1 12 13L4 13A3.25 3.25 0 0 1 0.75 9.75Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M5 5.75H11M8 5.75V10.5"/></>);

export const HighlightsIcon = /* @__PURE__ */ createIcon(
  "highlights",
  <g transform="scale(.8)"><path fill="currentColor" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" d="M10.00 3.00L12.29 7.44L17.23 8.25L13.71 11.81L14.47 16.75L10.00 14.50L5.53 16.75L6.29 11.81L2.77 8.25L7.71 7.44Z"/></g>,
  <><path fill="currentColor" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" d="M10.00 3.00L12.29 7.44L17.23 8.25L13.71 11.81L14.47 16.75L10.00 14.50L5.53 16.75L6.29 11.81L2.77 8.25L7.71 7.44Z"/></>,
);

export const HistoryIcon = /* @__PURE__ */ createIcon("history", <><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3.1 5.3A5.6 5.6 0 1 1 2.5 9M2.6 2V5.6H6.2"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M8 5.4V8.4L10 9.6"/></g></>);

export const IdeaIcon = /* @__PURE__ */ createIcon("idea", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M6.5 14.4H9.5"/></g><path fill="currentColor" d="M2.4 6.3a5.6 5.6 0 1 0 11.2 0a5.6 5.6 0 1 0 -11.2 0Z"/><path fill="currentColor" d="M5.4 9.8A0.8 0.8 0 0 1 6.2 9L9.8 9A0.8 0.8 0 0 1 10.6 9.8L10.6 11.4A0.8 0.8 0 0 1 9.8 12.2L6.2 12.2A0.8 0.8 0 0 1 5.4 11.4Z"/></>);

export const InfoIcon = /* @__PURE__ */ createIcon("info", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM6.95 8.05A1.05 1.05 0 0 1 8 7L8 7A1.05 1.05 0 0 1 9.05 8.05L9.05 11.05A1.05 1.05 0 0 1 8 12.1L8 12.1A1.05 1.05 0 0 1 6.95 11.05ZM6.85 4.8a1.15 1.15 0 1 0 2.3 0a1.15 1.15 0 1 0 -2.3 0Z"/>);

export const KeyboardIcon = /* @__PURE__ */ createIcon("keyboard", <path fill="currentColor" fillRule="evenodd" d="M0.75 6A3.25 3.25 0 0 1 4 2.75L12 2.75A3.25 3.25 0 0 1 15.25 6L15.25 10A3.25 3.25 0 0 1 12 13.25L4 13.25A3.25 3.25 0 0 1 0.75 10ZM3.45 6.2a0.95 0.95 0 1 0 1.9 0a0.95 0.95 0 1 0 -1.9 0ZM7.05 6.2a0.95 0.95 0 1 0 1.9 0a0.95 0.95 0 1 0 -1.9 0ZM10.65 6.2a0.95 0.95 0 1 0 1.9 0a0.95 0.95 0 1 0 -1.9 0ZM4.75 9.9A0.9 0.9 0 0 1 5.65 9L10.35 9A0.9 0.9 0 0 1 11.25 9.9L11.25 9.9A0.9 0.9 0 0 1 10.35 10.8L5.65 10.8A0.9 0.9 0 0 1 4.75 9.9Z"/>);

export const LayersIcon = /* @__PURE__ */ createIcon("layers", <><g opacity=".46"><path fill="currentColor" d="M7.26 5.66A1.4 1.4 0 0 1 8.74 5.66L14.1 9.01A1.4 1.4 0 0 1 14.1 11.39L8.74 14.74A1.4 1.4 0 0 1 7.26 14.74L1.9 11.39A1.4 1.4 0 0 1 1.9 9.01Z"/></g><path fill="currentColor" d="M7.26 1.06A1.4 1.4 0 0 1 8.74 1.06L14.1 4.41A1.4 1.4 0 0 1 14.1 6.79L8.74 10.14A1.4 1.4 0 0 1 7.26 10.14L1.9 6.79A1.4 1.4 0 0 1 1.9 4.41Z"/></>);

export const LibraryIcon = /* @__PURE__ */ createIcon(
  "library",
  <><g opacity=".46"><path fill="currentColor" d="M4.5 3.13A2.12 2.12 0 0 1 6.63 1L12 1A3 3 0 0 1 15 4L15 9.38A2.12 2.12 0 0 1 12.88 11.5L10.75 11.5L10.75 5.25L4.5 5.25Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1 7.25A3.25 3.25 0 0 1 4.25 4L8.75 4A3.25 3.25 0 0 1 12 7.25L12 11.75A3.25 3.25 0 0 1 8.75 15L4.25 15A3.25 3.25 0 0 1 1 11.75ZM4.7 7.56A0.9 0.9 0 0 1 6.09 6.81L9.05 8.75A0.9 0.9 0 0 1 9.05 10.25L6.09 12.19A0.9 0.9 0 0 1 4.7 11.44Z"/></>,
  <><g opacity=".46"><path fill="currentColor" d="M5.5 4A2.5 2.5 0 0 1 8 1.5L14.75 1.5A3.75 3.75 0 0 1 18.5 5.25L18.5 12A2.5 2.5 0 0 1 16 14.5L13.5 14.5L13.5 6.5L5.5 6.5Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1.5 9A4 4 0 0 1 5.5 5L11 5A4 4 0 0 1 15 9L15 14.5A4 4 0 0 1 11 18.5L5.5 18.5A4 4 0 0 1 1.5 14.5ZM6.1 9.44A1.1 1.1 0 0 1 7.81 8.52L11.31 10.83A1.1 1.1 0 0 1 11.31 12.67L7.81 14.98A1.1 1.1 0 0 1 6.1 14.06Z"/></>,
);

export const LinkIcon = /* @__PURE__ */ createIcon("link", <g transform="rotate(-45 8 8)"><g opacity=".46"><rect x="0.6" y="5" width="8.6" height="6" rx="3" fill="none" stroke="currentColor" strokeWidth="2.1"/></g><rect x="6.8" y="5" width="8.6" height="6" rx="3" fill="none" stroke="currentColor" strokeWidth="2.1"/></g>);

export const LiveIcon = /* @__PURE__ */ createIcon("live", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" d="M3.4 12.6A6.9 6.9 0 0 1 3.4 3.4M12.6 3.4A6.9 6.9 0 0 1 12.6 12.6"/></g><path fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" d="M5.55 10.35A3.6 3.6 0 0 1 5.55 5.65M10.45 5.65A3.6 3.6 0 0 1 10.45 10.35"/><path fill="currentColor" d="M6.4 8a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0Z"/></>);

export const LoadingIcon = /* @__PURE__ */ createIcon("loading", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.25 8a5.75 5.75 0 1 0 11.5 0a5.75 5.75 0 1 0 -11.5 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M8 2.25A5.75 5.75 0 0 1 13.75 8"/></>);

export const LockIcon = /* @__PURE__ */ createIcon("lock", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M4.75 8V5.25A3.25 3.25 0 0 1 11.25 5.25V8"/></g><path fill="currentColor" fillRule="evenodd" d="M1.75 9.75A3 3 0 0 1 4.75 6.75L11.25 6.75A3 3 0 0 1 14.25 9.75L14.25 12.25A3 3 0 0 1 11.25 15.25L4.75 15.25A3 3 0 0 1 1.75 12.25ZM6.6 11a1.4 1.4 0 1 0 2.8 0a1.4 1.4 0 1 0 -2.8 0Z"/></>);

export const LogOutIcon = /* @__PURE__ */ createIcon("log-out", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M7 2.25H5A2.75 2.75 0 0 0 2.25 5V11A2.75 2.75 0 0 0 5 13.75H7"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M6.75 8H13.5M10.5 4.75L13.75 8 10.5 11.25"/></>);

export const MagicIcon = /* @__PURE__ */ createIcon("magic", <><g opacity=".46"><path fill="currentColor" d="M11.61 9.22L11.51 9.65L11.37 10.01L11.2 10.32L10.98 10.58L10.72 10.8L10.41 10.97L10.05 11.11L9.62 11.21L9.48 11.27L9.42 11.32L9.33 11.45L9.3 11.6L9.33 11.75L9.37 11.82L9.48 11.93L9.62 11.99L10.05 12.09L10.41 12.23L10.72 12.4L10.98 12.62L11.2 12.88L11.37 13.19L11.51 13.55L11.61 13.98L11.67 14.12L11.78 14.23L11.85 14.27L12 14.3L12.15 14.27L12.22 14.23L12.33 14.12L12.39 13.98L12.49 13.55L12.63 13.19L12.8 12.88L13.02 12.62L13.28 12.4L13.59 12.23L13.95 12.09L14.38 11.99L14.52 11.93L14.63 11.82L14.67 11.75L14.7 11.6L14.67 11.45L14.63 11.38L14.52 11.27L14.38 11.21L13.95 11.11L13.59 10.97L13.28 10.8L13.02 10.58L12.8 10.32L12.63 10.01L12.49 9.65L12.37 9.15L12.28 9.02L12.22 8.97L12.15 8.93L12 8.9L11.85 8.93L11.78 8.97L11.67 9.08Z"/><path fill="currentColor" d="M3.81 1.12L3.7 1.61L3.54 2.03L3.34 2.39L3.08 2.68L2.79 2.94L2.43 3.14L2.01 3.3L1.52 3.41L1.38 3.47L1.32 3.52L1.23 3.65L1.2 3.8L1.21 3.88L1.27 4.02L1.38 4.13L1.52 4.19L2.01 4.3L2.43 4.46L2.79 4.66L3.08 4.92L3.34 5.21L3.54 5.57L3.7 5.99L3.81 6.48L3.87 6.62L3.92 6.68L4.05 6.77L4.2 6.8L4.35 6.77L4.48 6.68L4.53 6.62L4.59 6.48L4.7 5.99L4.86 5.57L5.06 5.21L5.32 4.92L5.61 4.66L5.97 4.46L6.39 4.3L6.88 4.19L7.02 4.13L7.13 4.02L7.17 3.95L7.2 3.8L7.17 3.65L7.13 3.58L7.02 3.47L6.88 3.41L6.39 3.3L5.97 3.14L5.61 2.94L5.32 2.68L5.06 2.39L4.86 2.03L4.7 1.61L4.57 1.05L4.53 0.98L4.42 0.87L4.28 0.81L4.2 0.8L4.05 0.83L3.98 0.87L3.87 0.98Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M3 13L12.5 3.5"/></>);

export const MailIcon = /* @__PURE__ */ createIcon("mail", <path fill="currentColor" fillRule="evenodd" d="M0.75 5.65A3.4 3.4 0 0 1 4.15 2.25L11.85 2.25A3.4 3.4 0 0 1 15.25 5.65L15.25 10.35A3.4 3.4 0 0 1 11.85 13.75L4.15 13.75A3.4 3.4 0 0 1 0.75 10.35ZM3.67 5.74A0.85 0.85 0 0 0 3.84 6.93L7.82 9.89A0.3 0.3 0 0 0 8.18 9.89L12.16 6.93A0.85 0.85 0 0 0 12.33 5.74L12.27 5.66A0.85 0.85 0 0 0 11.08 5.49L8.18 7.64A0.3 0.3 0 0 1 7.82 7.64L4.92 5.49A0.85 0.85 0 0 0 3.73 5.66Z"/>);

export const MenuIcon = /* @__PURE__ */ createIcon("menu", <><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 3.5H13.5M2.5 8H13.5"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 12.5H13.5"/></g></>);

export const MessageIcon = /* @__PURE__ */ createIcon("message", <><path fill="currentColor" d="M3.25 9.41A0.3 0.3 0 0 1 3.64 9.13L8.94 10.82A0.3 0.3 0 0 1 9.03 11.35L4.84 14.43A1 1 0 0 1 3.25 13.62Z"/><path fill="currentColor" fillRule="evenodd" d="M1 5A3.75 3.75 0 0 1 4.75 1.25L11.25 1.25A3.75 3.75 0 0 1 15 5L15 8.5A3.75 3.75 0 0 1 11.25 12.25L4.75 12.25A3.75 3.75 0 0 1 1 8.5ZM4.25 5.05A0.85 0.85 0 0 1 5.1 4.2L10.9 4.2A0.85 0.85 0 0 1 11.75 5.05L11.75 5.05A0.85 0.85 0 0 1 10.9 5.9L5.1 5.9A0.85 0.85 0 0 1 4.25 5.05ZM4.25 8.25A0.85 0.85 0 0 1 5.1 7.4L7.9 7.4A0.85 0.85 0 0 1 8.75 8.25L8.75 8.25A0.85 0.85 0 0 1 7.9 9.1L5.1 9.1A0.85 0.85 0 0 1 4.25 8.25Z"/></>);

export const MicIcon = /* @__PURE__ */ createIcon("mic", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.75 7.5A5.25 5.25 0 0 0 13.25 7.5M8 13V14.5"/></g><path fill="currentColor" d="M5 3.75A3 3 0 0 1 8 0.75L8 0.75A3 3 0 0 1 11 3.75L11 7.25A3 3 0 0 1 8 10.25L8 10.25A3 3 0 0 1 5 7.25Z"/></>);

export const MinusIcon = /* @__PURE__ */ createIcon("minus", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3 8H13"/>);

export const MonitorIcon = /* @__PURE__ */ createIcon("monitor", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5.25 14.1H10.75"/></g><path fill="currentColor" d="M0.75 4.25A3 3 0 0 1 3.75 1.25L12.25 1.25A3 3 0 0 1 15.25 4.25L15.25 8.75A3 3 0 0 1 12.25 11.75L3.75 11.75A3 3 0 0 1 0.75 8.75Z"/></>);

export const MoonIcon = /* @__PURE__ */ createIcon("moon", <path fill="currentColor" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" d="M13.6 9.8A6.1 6.1 0 1 1 6.2 2.4 5.2 5.2 0 0 0 13.6 9.8Z"/>);

export const MoreIcon = /* @__PURE__ */ createIcon("more", <><path fill="currentColor" d="M1.4 8a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0Z"/><path fill="currentColor" d="M6.4 8a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0Z"/><path fill="currentColor" d="M11.4 8a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0Z"/></>);

export const MoveIcon = /* @__PURE__ */ createIcon("move", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M2 8H14M4 5.8L1.8 8 4 10.2M12 5.8L14.2 8 12 10.2"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M8 2V14M5.8 4L8 1.8 10.2 4M5.8 12L8 14.2 10.2 12"/></>);

export const MusicIcon = /* @__PURE__ */ createIcon("music", <><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M6.5 12V4L13.5 2.4V10.4"/><path fill="currentColor" d="M1.65 12.2a2.75 2.75 0 1 0 5.5 0a2.75 2.75 0 1 0 -5.5 0Z"/><g opacity=".46"><path fill="currentColor" d="M8.65 10.6a2.75 2.75 0 1 0 5.5 0a2.75 2.75 0 1 0 -5.5 0Z"/></g></>);

export const MuteIcon = /* @__PURE__ */ createIcon("mute", <><path fill="currentColor" d="M0.75 6.85A1.6 1.6 0 0 1 2.35 5.25L3.89 5.25A0.3 0.3 0 0 0 4.08 5.18L6.89 2.94A1.3 1.3 0 0 1 9 3.95L9 12.05A1.3 1.3 0 0 1 6.89 13.06L4.08 10.82A0.3 0.3 0 0 0 3.89 10.75L2.35 10.75A1.6 1.6 0 0 1 0.75 9.15Z"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M11.75 6.1L15 9.9M15 6.1L11.75 9.9"/></g></>);

export const NoneIcon = /* @__PURE__ */ createIcon("none", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.25 8a5.75 5.75 0 1 0 11.5 0a5.75 5.75 0 1 0 -11.5 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 13.5L13.5 2.5"/></>);

export const PaletteIcon = /* @__PURE__ */ createIcon("palette", <path fill="currentColor" fillRule="evenodd" d="M8 1C12 1 15 3.7 15 7.2 15 9.6 13.4 10.6 11.6 10.6 10 10.6 9.5 11.4 9.8 12.6 10.2 14 9.4 15 8 15 4 15 1 11.9 1 8S4 1 8 1ZM3.4 8.3a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0ZM5.4 4.7a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0ZM9.5 5a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0Z"/>);

export const PauseIcon = /* @__PURE__ */ createIcon("pause", <><path fill="currentColor" d="M3 3.87A1.87 1.87 0 0 1 4.87 2L4.88 2A1.87 1.87 0 0 1 6.75 3.87L6.75 12.13A1.87 1.87 0 0 1 4.88 14L4.87 14A1.87 1.87 0 0 1 3 12.13Z"/><path fill="currentColor" d="M9.25 3.87A1.87 1.87 0 0 1 11.12 2L11.13 2A1.87 1.87 0 0 1 13 3.87L13 12.13A1.87 1.87 0 0 1 11.13 14L11.12 14A1.87 1.87 0 0 1 9.25 12.13Z"/></>);

export const PausedIcon = /* @__PURE__ */ createIcon("paused", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM5.1 6A1 1 0 0 1 6.1 5L6.1 5A1 1 0 0 1 7.1 6L7.1 10A1 1 0 0 1 6.1 11L6.1 11A1 1 0 0 1 5.1 10ZM8.9 6A1 1 0 0 1 9.9 5L9.9 5A1 1 0 0 1 10.9 6L10.9 10A1 1 0 0 1 9.9 11L9.9 11A1 1 0 0 1 8.9 10Z"/>);

export const PercentIcon = /* @__PURE__ */ createIcon("percent", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3.5 12.5L12.5 3.5"/></g><path fill="currentColor" d="M1.5 4.1a2.6 2.6 0 1 0 5.2 0a2.6 2.6 0 1 0 -5.2 0Z"/><path fill="currentColor" d="M9.3 11.9a2.6 2.6 0 1 0 5.2 0a2.6 2.6 0 1 0 -5.2 0Z"/></>);

export const PhoneIcon = /* @__PURE__ */ createIcon("phone", <><path fill="currentColor" fillRule="evenodd" d="M2.75 3.7A3.2 3.2 0 0 1 5.95 0.5L10.05 0.5A3.2 3.2 0 0 1 13.25 3.7L13.25 12.3A3.2 3.2 0 0 1 10.05 15.5L5.95 15.5A3.2 3.2 0 0 1 2.75 12.3ZM4.75 3.8A1.3 1.3 0 0 1 6.05 2.5L9.95 2.5A1.3 1.3 0 0 1 11.25 3.8L11.25 10.3A1.3 1.3 0 0 1 9.95 11.6L6.05 11.6A1.3 1.3 0 0 1 4.75 10.3ZM6.6 13.37A0.57 0.57 0 0 1 7.17 12.8L8.83 12.8A0.57 0.57 0 0 1 9.4 13.37L9.4 13.38A0.57 0.57 0 0 1 8.83 13.95L7.17 13.95A0.57 0.57 0 0 1 6.6 13.38Z"/><g opacity=".46"><path fill="currentColor" d="M4.75 3.8A1.3 1.3 0 0 1 6.05 2.5L9.95 2.5A1.3 1.3 0 0 1 11.25 3.8L11.25 10.3A1.3 1.3 0 0 1 9.95 11.6L6.05 11.6A1.3 1.3 0 0 1 4.75 10.3Z"/></g></>);

export const PlayIcon = /* @__PURE__ */ createIcon("play", <path fill="currentColor" stroke="currentColor" strokeWidth="2.75" strokeLinejoin="round" d="M5 3.4L12.5 8 5 12.6Z"/>);

export const PlaylistIcon = /* @__PURE__ */ createIcon("playlist", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 3.5H13.5M2.5 8H6M2.5 12.5H6"/></g><path fill="currentColor" stroke="currentColor" strokeWidth="2.25" strokeLinejoin="round" d="M10 8.4L13.7 11 10 13.6Z"/></>);

export const PlugIcon = /* @__PURE__ */ createIcon(
  "agents",
  <g transform="rotate(45 8 8)"><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5.75 1.25V6M10.25 1.25V6"/></g><path fill="currentColor" d="M3 6.25A1.5 1.5 0 0 1 4.5 4.75L11.5 4.75A1.5 1.5 0 0 1 13 6.25L13 8.5A3.75 3.75 0 0 1 9.25 12.25L6.75 12.25A3.75 3.75 0 0 1 3 8.5Z"/><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M8 12V15.25"/></g>,
  <g transform="rotate(45 10 10)"><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M7.2 1.6V7M12.8 1.6V7"/></g><path fill="currentColor" d="M3.75 7.9A1.9 1.9 0 0 1 5.65 6L14.35 6A1.9 1.9 0 0 1 16.25 7.9L16.25 10.7A4.7 4.7 0 0 1 11.55 15.4L8.45 15.4A4.7 4.7 0 0 1 3.75 10.7Z"/><path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M10 15V19"/></g>,
);

export const PlusIcon = /* @__PURE__ */ createIcon(
  "create",
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M2.5 8H13.5"/></g><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M8 2.5V13.5"/></>,
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" d="M3.25 10H16.75"/></g><path fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" d="M10 3.25V16.75"/></>,
);

export const PublishIcon = /* @__PURE__ */ createIcon(
  "publish",
  <><g opacity=".46"><path fill="currentColor" d="M13.09 1.49L6.19 8.39L6.07 8.54L5.98 8.71L5.92 8.9L5.9 9.09L5.92 9.28L5.97 9.47L6.06 9.64L9.06 14.34L9.18 14.5L9.34 14.63L9.52 14.73L9.72 14.78L9.92 14.8L10.12 14.77L10.32 14.71L10.49 14.61L10.64 14.47L10.76 14.3L10.85 14.12L14.75 2.52L14.79 2.33L14.8 2.14L14.77 1.95L14.7 1.77L14.61 1.61L14.48 1.47L14.33 1.35L14.16 1.27L13.97 1.21L13.78 1.2L13.59 1.22L13.41 1.28L13.24 1.37Z"/></g><path fill="currentColor" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" d="M13.8 2.2L2.2 6.1 6.9 9.1Z"/></>,
  <><g opacity=".46"><path fill="currentColor" d="M16.32 1.92L7.72 10.52L7.56 10.7L7.45 10.92L7.37 11.15L7.35 11.39L7.37 11.64L7.44 11.87L7.55 12.09L11.35 17.89L11.51 18.08L11.71 18.24L11.94 18.36L12.18 18.43L12.43 18.45L12.69 18.42L12.93 18.33L13.14 18.2L13.33 18.03L13.48 17.83L13.59 17.6L18.39 3.2L18.44 2.96L18.45 2.72L18.41 2.49L18.33 2.26L18.21 2.06L18.05 1.88L17.86 1.74L17.64 1.63L17.41 1.57L17.17 1.55L16.94 1.58L16.71 1.65L16.5 1.76Z"/></g><path fill="currentColor" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" d="M17.2 2.8L2.8 7.6 8.6 11.4Z"/></>,
);

export const RecapIcon = /* @__PURE__ */ createIcon(
  "recap",
  <g transform="scale(.8)"><path fill="currentColor" fillRule="evenodd" d="M3 4.5A3 3 0 0 1 6 1.5H14A3 3 0 0 1 17 4.5V15.5A3 3 0 0 1 14 18.5H6A3 3 0 0 1 3 15.5ZM6.2 6.1a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0Z M6.2 10a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0Z M6.2 13.9a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0ZM9 6.1A0.75 0.75 0 0 1 9.75 5.35H13.25A0.75 0.75 0 0 1 14 6.1V6.1A0.75 0.75 0 0 1 13.25 6.85H9.75A0.75 0.75 0 0 1 9 6.1ZM9 10.0A0.75 0.75 0 0 1 9.75 9.25H13.25A0.75 0.75 0 0 1 14 10.0V10.0A0.75 0.75 0 0 1 13.25 10.75H9.75A0.75 0.75 0 0 1 9 10.0ZM9 13.9A0.75 0.75 0 0 1 9.75 13.15H13.25A0.75 0.75 0 0 1 14 13.9V13.9A0.75 0.75 0 0 1 13.25 14.65H9.75A0.75 0.75 0 0 1 9 13.9Z"/></g>,
  <><path fill="currentColor" fillRule="evenodd" d="M3 4.5A3 3 0 0 1 6 1.5H14A3 3 0 0 1 17 4.5V15.5A3 3 0 0 1 14 18.5H6A3 3 0 0 1 3 15.5ZM6.2 6.1a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0Z M6.2 10a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0Z M6.2 13.9a.9 .9 0 0 1 1.8 0a.9 .9 0 0 1 -1.8 0ZM9 6.1A0.75 0.75 0 0 1 9.75 5.35H13.25A0.75 0.75 0 0 1 14 6.1V6.1A0.75 0.75 0 0 1 13.25 6.85H9.75A0.75 0.75 0 0 1 9 6.1ZM9 10.0A0.75 0.75 0 0 1 9.75 9.25H13.25A0.75 0.75 0 0 1 14 10.0V10.0A0.75 0.75 0 0 1 13.25 10.75H9.75A0.75 0.75 0 0 1 9 10.0ZM9 13.9A0.75 0.75 0 0 1 9.75 13.15H13.25A0.75 0.75 0 0 1 14 13.9V13.9A0.75 0.75 0 0 1 13.25 14.65H9.75A0.75 0.75 0 0 1 9 13.9Z"/></>,
);

export const RedoIcon = /* @__PURE__ */ createIcon("redo", <g transform="matrix(-1 0 0 1 16 0)"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5.75 2.75L2.5 6 5.75 9.25M3 6H9.75a3.75 3.75 0 0 1 0 7.5H6.5"/></g>);

export const RefreshIcon = /* @__PURE__ */ createIcon("refresh", <><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 7.5A5.6 5.6 0 0 1 12.9 5.3M13.4 2V5.6H9.8"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M13.5 8.5A5.6 5.6 0 0 1 3.1 10.7M2.6 14V10.4H6.2"/></g></>);

export const RepeatIcon = /* @__PURE__ */ createIcon("repeat", <><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M2.5 7.25V6.5A2.75 2.75 0 0 1 5.25 3.75H13M10.75 1.5L13 3.75 10.75 6"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M13.5 8.75V9.5A2.75 2.75 0 0 1 10.75 12.25H3M5.25 14.5L3 12.25 5.25 10"/></g></>);

export const ReplaceIcon = /* @__PURE__ */ createIcon("replace", <><g opacity=".46"><path fill="currentColor" d="M1 3.2A2.2 2.2 0 0 1 3.2 1L5.3 1A2.2 2.2 0 0 1 7.5 3.2L7.5 5.3A2.2 2.2 0 0 1 5.3 7.5L3.2 7.5A2.2 2.2 0 0 1 1 5.3Z"/><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M5.5 13.5H5A2.5 2.5 0 0 1 2.5 11V10.5"/></g><path fill="currentColor" d="M8.5 10.7A2.2 2.2 0 0 1 10.7 8.5L12.8 8.5A2.2 2.2 0 0 1 15 10.7L15 12.8A2.2 2.2 0 0 1 12.8 15L10.7 15A2.2 2.2 0 0 1 8.5 12.8Z"/><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M10.5 2.5H11A2.5 2.5 0 0 1 13.5 5V5.5"/></>);

export const RestartIcon = /* @__PURE__ */ createIcon("restart", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3.1 5.3A5.6 5.6 0 1 1 2.5 9M2.6 2V5.6H6.2"/>);

export const SaveIcon = /* @__PURE__ */ createIcon("save", <><path fill="currentColor" fillRule="evenodd" d="M1.5 4.75A3.25 3.25 0 0 1 4.75 1.5L11.25 1.5A3.25 3.25 0 0 1 14.5 4.75L14.5 11.25A3.25 3.25 0 0 1 11.25 14.5L4.75 14.5A3.25 3.25 0 0 1 1.5 11.25ZM4.75 4.82A1.07 1.07 0 0 1 5.82 3.75L8.93 3.75A1.07 1.07 0 0 1 10 4.82L10 4.83A1.07 1.07 0 0 1 8.93 5.9L5.82 5.9A1.07 1.07 0 0 1 4.75 4.83ZM5.9 10.25a2.1 2.1 0 1 0 4.2 0a2.1 2.1 0 1 0 -4.2 0Z"/><g opacity=".46"><path fill="currentColor" d="M5.9 10.25a2.1 2.1 0 1 0 4.2 0a2.1 2.1 0 1 0 -4.2 0Z"/></g></>);

export const ScanSearchIcon = /* @__PURE__ */ createIcon("scan-search", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M1.75 5V4.5A2.75 2.75 0 0 1 4.5 1.75H5M11 1.75H11.5A2.75 2.75 0 0 1 14.25 4.5V5M14.25 11V11.5A2.75 2.75 0 0 1 11.5 14.25H11M5 14.25H4.5A2.75 2.75 0 0 1 1.75 11.5V11"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M4.7 7.4a2.7 2.7 0 1 0 5.4 0a2.7 2.7 0 1 0 -5.4 0Z"/><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M9.6 9.6L11.4 11.4"/></>);

export const ScreenIcon = /* @__PURE__ */ createIcon("screen", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5.25 14.1H10.75"/></g><path fill="currentColor" fillRule="evenodd" d="M0.75 4.25A3 3 0 0 1 3.75 1.25L12.25 1.25A3 3 0 0 1 15.25 4.25L15.25 8.75A3 3 0 0 1 12.25 11.75L3.75 11.75A3 3 0 0 1 0.75 8.75ZM6 4.63A0.7 0.7 0 0 1 7.06 4.03L10.19 5.9A0.7 0.7 0 0 1 10.19 7.1L7.06 8.97A0.7 0.7 0 0 1 6 8.37Z"/></>);

export const SearchIcon = /* @__PURE__ */ createIcon(
  "search",
  <><g opacity=".46"><path fill="currentColor" d="M3 7a4 4 0 1 0 8 0a4 4 0 1 0 -8 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M2.25 7a4.75 4.75 0 1 0 9.5 0a4.75 4.75 0 1 0 -9.5 0Z"/><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M11.2 11.2L13.5 13.5"/></>,
  <><g opacity=".46"><path fill="currentColor" d="M3.75 8.75a5 5 0 1 0 10 0a5 5 0 1 0 -10 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M3 8.75a5.75 5.75 0 1 0 11.5 0a5.75 5.75 0 1 0 -11.5 0Z"/><path fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" d="M14 14L16.75 16.75"/></>,
);

export const SeriesIcon = /* @__PURE__ */ createIcon("series", <><g opacity=".46"><path fill="currentColor" d="M6 4.1A1.6 1.6 0 0 1 7.6 2.5L8.4 2.5A1.6 1.6 0 0 1 10 4.1L10 11.9A1.6 1.6 0 0 1 8.4 13.5L7.6 13.5A1.6 1.6 0 0 1 6 11.9Z"/><path fill="currentColor" d="M11 4.1A1.6 1.6 0 0 1 12.6 2.5L13.4 2.5A1.6 1.6 0 0 1 15 4.1L15 11.9A1.6 1.6 0 0 1 13.4 13.5L12.6 13.5A1.6 1.6 0 0 1 11 11.9Z"/></g><path fill="currentColor" d="M1 4.1A1.6 1.6 0 0 1 2.6 2.5L3.4 2.5A1.6 1.6 0 0 1 5 4.1L5 11.9A1.6 1.6 0 0 1 3.4 13.5L2.6 13.5A1.6 1.6 0 0 1 1 11.9Z"/></>);

export const SeriesPartsIcon = /* @__PURE__ */ createIcon(
  "series-parts",
  <g transform="scale(.8)"><g opacity=".46"><rect x="10.6" y="2.5" width="8" height="15" rx="2.5" fill="currentColor"/></g><path fill="currentColor" fillRule="evenodd" d="M1.4 5.0A2.5 2.5 0 0 1 3.9 2.5H6.9A2.5 2.5 0 0 1 9.4 5.0V15.0A2.5 2.5 0 0 1 6.9 17.5H3.9A2.5 2.5 0 0 1 1.4 15.0ZM6.79 6.70V13.30H5.07V8.88L3.01 10.00V8.28L5.33 6.70Z"/><path fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" d="M13.2 8.5A1.5 1.5 0 0 1 16.1 8.9C16.1 10.1 13.3 11.3 13.1 12.9H16.2"/></g>,
  <><g opacity=".46"><rect x="10.6" y="2.5" width="8" height="15" rx="2.5" fill="currentColor"/></g><path fill="currentColor" fillRule="evenodd" d="M1.4 5.0A2.5 2.5 0 0 1 3.9 2.5H6.9A2.5 2.5 0 0 1 9.4 5.0V15.0A2.5 2.5 0 0 1 6.9 17.5H3.9A2.5 2.5 0 0 1 1.4 15.0ZM6.79 6.70V13.30H5.07V8.88L3.01 10.00V8.28L5.33 6.70Z"/><path fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" d="M13.2 8.5A1.5 1.5 0 0 1 16.1 8.9C16.1 10.1 13.3 11.3 13.1 12.9H16.2"/></>,
);

export const ServerIcon = /* @__PURE__ */ createIcon("server", <><g opacity=".46"><path fill="currentColor" d="M1 3.9A2.4 2.4 0 0 1 3.4 1.5L12.6 1.5A2.4 2.4 0 0 1 15 3.9L15 4.85A2.4 2.4 0 0 1 12.6 7.25L3.4 7.25A2.4 2.4 0 0 1 1 4.85Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1 11.15A2.4 2.4 0 0 1 3.4 8.75L12.6 8.75A2.4 2.4 0 0 1 15 11.15L15 12.1A2.4 2.4 0 0 1 12.6 14.5L3.4 14.5A2.4 2.4 0 0 1 1 12.1ZM3.35 11.6a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0ZM8 11.6A0.8 0.8 0 0 1 8.8 10.8L11.2 10.8A0.8 0.8 0 0 1 12 11.6L12 11.6A0.8 0.8 0 0 1 11.2 12.4L8.8 12.4A0.8 0.8 0 0 1 8 11.6Z"/></>);

export const SettingsIcon = /* @__PURE__ */ createIcon(
  "settings",
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M2.25 4.5H13.75M2.25 11.5H13.75"/></g><path fill="currentColor" d="M7.5 4.5a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z"/><path fill="currentColor" d="M2.5 11.5a3 3 0 1 0 6 0a3 3 0 1 0 -6 0Z"/></>,
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M3 5.75H17M3 14.25H17"/></g><path fill="currentColor" d="M9.4 5.75a3.6 3.6 0 1 0 7.2 0a3.6 3.6 0 1 0 -7.2 0Z"/><path fill="currentColor" d="M3.4 14.25a3.6 3.6 0 1 0 7.2 0a3.6 3.6 0 1 0 -7.2 0Z"/></>,
);

export const ShareIcon = /* @__PURE__ */ createIcon(
  "social",
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" d="M4 8L9.85 11.22"/><path fill="currentColor" d="M9.4 12.4a2.6 2.6 0 1 0 5.2 0a2.6 2.6 0 1 0 -5.2 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M4 8L12 3.6"/><path fill="currentColor" d="M9.4 3.6a2.6 2.6 0 1 0 5.2 0a2.6 2.6 0 1 0 -5.2 0Z"/><path fill="currentColor" d="M1 8a2.8 2.8 0 1 0 5.6 0a2.8 2.8 0 1 0 -5.6 0Z"/></>,
  <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" d="M5 10L12.35 14.05"/><path fill="currentColor" d="M11.8 15.4a3.2 3.2 0 1 0 6.4 0a3.2 3.2 0 1 0 -6.4 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M5 10L15 4.5"/><path fill="currentColor" d="M11.8 4.6a3.2 3.2 0 1 0 6.4 0a3.2 3.2 0 1 0 -6.4 0Z"/><path fill="currentColor" d="M1.4 10a3.4 3.4 0 1 0 6.8 0a3.4 3.4 0 1 0 -6.8 0Z"/></>,
);

export const ShieldAlertIcon = /* @__PURE__ */ createIcon("shield-alert", <path fill="currentColor" fillRule="evenodd" d="M7.2 1.1Q8 .8 8.8 1.1L12.7 2.5Q14 3 14 4.4V7.7C14 11.2 12 13.7 8.8 15.1Q8 15.4 7.2 15.1C4 13.7 2 11.2 2 7.7V4.4Q2 3 3.3 2.5ZM6.95 5.25A1.05 1.05 0 0 1 8 4.2L8 4.2A1.05 1.05 0 0 1 9.05 5.25L9.05 7.85A1.05 1.05 0 0 1 8 8.9L8 8.9A1.05 1.05 0 0 1 6.95 7.85ZM6.85 11.1a1.15 1.15 0 1 0 2.3 0a1.15 1.15 0 1 0 -2.3 0Z"/>);

export const ShieldIcon = /* @__PURE__ */ createIcon("shield", <path fill="currentColor" fillRule="evenodd" d="M7.2 1.1Q8 .8 8.8 1.1L12.7 2.5Q14 3 14 4.4V7.7C14 11.2 12 13.7 8.8 15.1Q8 15.4 7.2 15.1C4 13.7 2 11.2 2 7.7V4.4Q2 3 3.3 2.5ZM5.07 8.14A0.85 0.85 0 0 0 5.09 9.34L7.03 11.18A0.3 0.3 0 0 0 7.46 11.16L11 7.23A0.85 0.85 0 0 0 10.94 6.03L10.86 5.97A0.85 0.85 0 0 0 9.66 6.03L7.36 8.58A0.3 0.3 0 0 1 6.93 8.6L6.34 8.03A0.85 0.85 0 0 0 5.13 8.06Z"/>);

export const SkipBackIcon = /* @__PURE__ */ createIcon("skip-back", <g transform="matrix(-1 0 0 1 16 0)"><path fill="currentColor" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" d="M4 4L9.6 8 4 12Z"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M13.25 3.5V12.5"/></g></g>);

export const SkipForwardIcon = /* @__PURE__ */ createIcon("skip-forward", <><path fill="currentColor" stroke="currentColor" strokeWidth="2.5" strokeLinejoin="round" d="M4 4L9.6 8 4 12Z"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M13.25 3.5V12.5"/></g></>);

export const SlidesIcon = /* @__PURE__ */ createIcon("slides", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M5.9 11L4.5 14.4M10.1 11L11.5 14.4"/></g><path fill="currentColor" fillRule="evenodd" d="M0.75 4A2.75 2.75 0 0 1 3.5 1.25L12.5 1.25A2.75 2.75 0 0 1 15.25 4L15.25 8.25A2.75 2.75 0 0 1 12.5 11L3.5 11A2.75 2.75 0 0 1 0.75 8.25ZM4 7.05A0.85 0.85 0 0 1 4.85 6.2L4.85 6.2A0.85 0.85 0 0 1 5.7 7.05L5.7 7.85A0.85 0.85 0 0 1 4.85 8.7L4.85 8.7A0.85 0.85 0 0 1 4 7.85ZM7.15 4.45A0.85 0.85 0 0 1 8 3.6L8 3.6A0.85 0.85 0 0 1 8.85 4.45L8.85 7.85A0.85 0.85 0 0 1 8 8.7L8 8.7A0.85 0.85 0 0 1 7.15 7.85ZM10.3 5.85A0.85 0.85 0 0 1 11.15 5L11.15 5A0.85 0.85 0 0 1 12 5.85L12 7.85A0.85 0.85 0 0 1 11.15 8.7L11.15 8.7A0.85 0.85 0 0 1 10.3 7.85Z"/></>);

export const SparklesIcon = /* @__PURE__ */ createIcon("sparkles", <><path fill="currentColor" stroke="currentColor" strokeWidth="1.1" strokeLinejoin="round" d="M6.6 3.5999999999999996Q7.3839999999999995 8.415999999999999 12.2 9.2Q7.3839999999999995 9.984 6.6 14.799999999999999Q5.816 9.984 1 9.2Q5.816 8.415999999999999 6.6 3.5999999999999996Z"/><g opacity=".46"><path fill="currentColor" d="M12.28 0.83L12.16 1.34L12.03 1.69L11.86 1.99L11.65 2.25L11.39 2.46L11.09 2.63L10.74 2.76L10.31 2.86L10.15 2.93L10.08 2.98L9.98 3.13L9.95 3.3L9.96 3.39L10.03 3.55L10.15 3.67L10.31 3.74L10.74 3.84L11.09 3.97L11.39 4.14L11.65 4.35L11.86 4.61L12.03 4.91L12.16 5.26L12.26 5.69L12.33 5.85L12.45 5.97L12.61 6.04L12.7 6.05L12.79 6.04L12.95 5.97L13.07 5.85L13.14 5.69L13.24 5.26L13.37 4.91L13.54 4.61L13.75 4.35L14.01 4.14L14.31 3.97L14.66 3.84L15.09 3.74L15.25 3.67L15.37 3.55L15.44 3.39L15.45 3.3L15.44 3.21L15.37 3.05L15.25 2.93L15.09 2.86L14.66 2.76L14.31 2.63L14.01 2.46L13.75 2.25L13.54 1.99L13.37 1.69L13.24 1.34L13.12 0.83L13.02 0.68L12.95 0.63L12.79 0.56L12.61 0.56L12.53 0.58L12.38 0.68Z"/></g></>);

export const StarIcon = /* @__PURE__ */ createIcon("star", <path fill="currentColor" d="M7.1 1.36A1 1 0 0 1 8.9 1.36L10.58 4.81A0.3 0.3 0 0 0 10.8 4.98L14.61 5.51A1 1 0 0 1 15.17 7.22L12.4 9.88A0.3 0.3 0 0 0 12.31 10.15L12.99 13.93A1 1 0 0 1 11.53 14.99L8.14 13.18A0.3 0.3 0 0 0 7.86 13.18L4.47 14.99A1 1 0 0 1 3.01 13.93L3.69 10.15A0.3 0.3 0 0 0 3.6 9.88L0.83 7.22A1 1 0 0 1 1.39 5.51L5.2 4.98A0.3 0.3 0 0 0 5.42 4.81Z"/>);

export const StopIcon = /* @__PURE__ */ createIcon("stop", <path fill="currentColor" d="M2.75 6A3.25 3.25 0 0 1 6 2.75L10 2.75A3.25 3.25 0 0 1 13.25 6L13.25 10A3.25 3.25 0 0 1 10 13.25L6 13.25A3.25 3.25 0 0 1 2.75 10Z"/>);

export const SuccessIcon = /* @__PURE__ */ createIcon("success", <path fill="currentColor" fillRule="evenodd" d="M1 8a7 7 0 1 0 14 0a7 7 0 1 0 -14 0ZM4.57 8.34A0.9 0.9 0 0 0 4.59 9.61L6.83 11.75A0.3 0.3 0 0 0 7.26 11.73L11.51 7A0.9 0.9 0 0 0 11.44 5.73L11.36 5.67A0.9 0.9 0 0 0 10.09 5.73L7.16 9A0.3 0.3 0 0 1 6.73 9.02L5.91 8.24A0.9 0.9 0 0 0 4.63 8.26Z"/>);

export const SunIcon = /* @__PURE__ */ createIcon("sun", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M8 1.1V1.4M8 14.6V14.9M1.1 8H1.4M14.6 8H14.9M3.1 3.1L3.3 3.3M12.7 12.7L12.9 12.9M12.9 3.1L12.7 3.3M3.3 12.7L3.1 12.9"/></g><path fill="currentColor" d="M3.9 8a4.1 4.1 0 1 0 8.2 0a4.1 4.1 0 1 0 -8.2 0Z"/></>);

export const TargetIcon = /* @__PURE__ */ createIcon("target", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.15 8a5.85 5.85 0 1 0 11.7 0a5.85 5.85 0 1 0 -11.7 0Z"/></g><path fill="currentColor" d="M5.25 8a2.75 2.75 0 1 0 5.5 0a2.75 2.75 0 1 0 -5.5 0Z"/></>);

export const TeamIcon = /* @__PURE__ */ createIcon("team", <><g opacity=".46"><path fill="currentColor" d="M8.2 4.7a2.8 2.8 0 1 0 5.6 0a2.8 2.8 0 1 0 -5.6 0Z"/><path fill="currentColor" d="M8 9L11 9L13.3 9A2.3 2.3 0 0 1 15.6 11.3L15.6 12.8A1.8 1.8 0 0 1 13.8 14.6L8 14.6Z"/></g><path fill="currentColor" d="M2.84 4.5a3.06 3.06 0 1 0 6.12 0a3.06 3.06 0 1 0 -6.12 0Z"/><path fill="currentColor" d="M0.5 12A3 3 0 0 1 3.5 9L8.3 9A3 3 0 0 1 11.3 12L11.3 13.1A1.9 1.9 0 0 1 9.4 15L2.4 15A1.9 1.9 0 0 1 0.5 13.1Z"/></>);

export const TextIcon = /* @__PURE__ */ createIcon("text", <path fill="none" stroke="currentColor" strokeWidth="2.75" strokeLinecap="round" strokeLinejoin="round" d="M3 3.25H13M8 3.25V13"/>);

export const ThinkingIcon = /* @__PURE__ */ createIcon("thinking", <><g opacity=".46"><path fill="currentColor" d="M3.3 12.9a1.9 1.9 0 1 0 3.8 0a1.9 1.9 0 1 0 -3.8 0Z"/><path fill="currentColor" d="M1.1 14.7a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0 -2.2 0Z"/></g><path fill="currentColor" fillRule="evenodd" d="M1 5.8A4.8 4.8 0 0 1 5.8 1L10.2 1A4.8 4.8 0 0 1 15 5.8L15 5.95A4.8 4.8 0 0 1 10.2 10.75L5.8 10.75A4.8 4.8 0 0 1 1 5.95ZM3.55 5.9a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0ZM6.95 5.9a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0ZM10.35 5.9a1.05 1.05 0 1 0 2.1 0a1.05 1.05 0 1 0 -2.1 0Z"/></>);

export const TicketIcon = /* @__PURE__ */ createIcon("ticket", <><path fill="currentColor" d="M9.6 3.7A.7 .7 0 0 0 8.9 3H3.5A2.75 2.75 0 0 0 .75 5.75V5.9A2.2 2.2 0 0 1 .75 10.1V10.25A2.75 2.75 0 0 0 3.5 13H8.9A.7 .7 0 0 0 9.6 12.3Z"/><g opacity=".46"><path fill="currentColor" d="M11 3.7A.7 .7 0 0 1 11.7 3H12.5A2.75 2.75 0 0 1 15.25 5.75V5.9A2.2 2.2 0 0 0 15.25 10.1V10.25A2.75 2.75 0 0 1 12.5 13H11.7A.7 .7 0 0 1 11 12.3Z"/></g></>);

export const TopicIcon = /* @__PURE__ */ createIcon(
  "topic",
  <g transform="scale(.8)"><path fill="currentColor" fillRule="evenodd" d="M10 1.8C15 1.8 18.5 4.9 18.5 9S15 16.2 10 16.2C9.1 16.2 8.2 16.1 7.4 15.9L4 17.9C3.1 18.4 2.2 17.7 2.4 16.7L2.9 14C2 12.6 1.5 10.9 1.5 9 1.5 4.9 5 1.8 10 1.8ZM14.39 8.00L14.50 7.60L14.39 7.20L14.10 6.91L13.70 6.80L12.79 6.80L12.94 5.60L12.89 5.19L12.64 4.86L12.25 4.71L11.84 4.76L11.51 5.01L11.36 5.40L11.18 6.80L9.39 6.80L9.54 5.60L9.49 5.19L9.24 4.86L8.85 4.71L8.44 4.76L8.11 5.01L7.96 5.40L7.78 6.80L6.50 6.80L6.10 6.91L5.81 7.20L5.70 7.60L5.81 8.00L6.10 8.29L6.50 8.40L7.57 8.40L7.42 9.60L6.20 9.60L5.80 9.71L5.51 10.00L5.40 10.40L5.51 10.80L5.80 11.09L6.20 11.20L7.21 11.20L7.06 12.40L7.11 12.81L7.36 13.14L7.75 13.29L8.16 13.24L8.49 12.99L8.64 12.60L8.82 11.20L10.61 11.20L10.46 12.40L10.51 12.81L10.76 13.14L11.15 13.29L11.56 13.24L11.89 12.99L12.04 12.60L12.22 11.20L13.40 11.20L13.80 11.09L14.09 10.80L14.20 10.40L14.09 10.00L13.80 9.71L13.40 9.60L12.43 9.60L12.58 8.40L13.70 8.40L14.10 8.29ZM9.18 8.40L10.97 8.40L10.82 9.60L9.03 9.60Z"/></g>,
  <><path fill="currentColor" fillRule="evenodd" d="M10 1.8C15 1.8 18.5 4.9 18.5 9S15 16.2 10 16.2C9.1 16.2 8.2 16.1 7.4 15.9L4 17.9C3.1 18.4 2.2 17.7 2.4 16.7L2.9 14C2 12.6 1.5 10.9 1.5 9 1.5 4.9 5 1.8 10 1.8ZM14.39 8.00L14.50 7.60L14.39 7.20L14.10 6.91L13.70 6.80L12.79 6.80L12.94 5.60L12.89 5.19L12.64 4.86L12.25 4.71L11.84 4.76L11.51 5.01L11.36 5.40L11.18 6.80L9.39 6.80L9.54 5.60L9.49 5.19L9.24 4.86L8.85 4.71L8.44 4.76L8.11 5.01L7.96 5.40L7.78 6.80L6.50 6.80L6.10 6.91L5.81 7.20L5.70 7.60L5.81 8.00L6.10 8.29L6.50 8.40L7.57 8.40L7.42 9.60L6.20 9.60L5.80 9.71L5.51 10.00L5.40 10.40L5.51 10.80L5.80 11.09L6.20 11.20L7.21 11.20L7.06 12.40L7.11 12.81L7.36 13.14L7.75 13.29L8.16 13.24L8.49 12.99L8.64 12.60L8.82 11.20L10.61 11.20L10.46 12.40L10.51 12.81L10.76 13.14L11.15 13.29L11.56 13.24L11.89 12.99L12.04 12.60L12.22 11.20L13.40 11.20L13.80 11.09L14.09 10.80L14.20 10.40L14.09 10.00L13.80 9.71L13.40 9.60L12.43 9.60L12.58 8.40L13.70 8.40L14.10 8.29ZM9.18 8.40L10.97 8.40L10.82 9.60L9.03 9.60Z"/></>,
);

export const TrailerIcon = /* @__PURE__ */ createIcon(
  "trailer",
  <g transform="scale(.8)"><path fill="currentColor" transform="rotate(-12 1.5 7.4)" d="M2.9 3.2H5.1L3.6 7.1H1.5V4.6A1.4 1.4 0 0 1 2.9 3.2ZM6.9 3.2H10.2L8.7 7.1H5.4ZM12 3.2H15.3L13.8 7.1H10.5ZM17.1 3.2A1.4 1.4 0 0 1 18.5 4.6V5.7A1.4 1.4 0 0 1 17.1 7.1H15.6Z"/><path fill="currentColor" fillRule="evenodd" d="M1.5 8.5H17.3A1.2 1.2 0 0 1 18.5 9.7V15.5A3 3 0 0 1 15.5 18.5H4.5A3 3 0 0 1 1.5 15.5ZM8.23 11.46V15.34A0.65 0.65 0 0 0 9.20 15.91L12.22 13.97A0.65 0.65 0 0 0 12.22 12.83L9.20 10.89A0.65 0.65 0 0 0 8.23 11.46Z"/></g>,
  <><path fill="currentColor" transform="rotate(-12 1.5 7.4)" d="M2.9 3.2H5.1L3.6 7.1H1.5V4.6A1.4 1.4 0 0 1 2.9 3.2ZM6.9 3.2H10.2L8.7 7.1H5.4ZM12 3.2H15.3L13.8 7.1H10.5ZM17.1 3.2A1.4 1.4 0 0 1 18.5 4.6V5.7A1.4 1.4 0 0 1 17.1 7.1H15.6Z"/><path fill="currentColor" fillRule="evenodd" d="M1.5 8.5H17.3A1.2 1.2 0 0 1 18.5 9.7V15.5A3 3 0 0 1 15.5 18.5H4.5A3 3 0 0 1 1.5 15.5ZM8.23 11.46V15.34A0.65 0.65 0 0 0 9.20 15.91L12.22 13.97A0.65 0.65 0 0 0 12.22 12.83L9.20 10.89A0.65 0.65 0 0 0 8.23 11.46Z"/></>,
);

export const TrashIcon = /* @__PURE__ */ createIcon("trash", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M2.5 3.6H13.5M6.75 1.9H9.25"/></g><path fill="currentColor" fillRule="evenodd" d="M2.82 6.96A0.9 0.9 0 0 1 3.72 6L12.28 6A0.9 0.9 0 0 1 13.18 6.96L12.77 12.59A2.6 2.6 0 0 1 10.18 15L5.82 15A2.6 2.6 0 0 1 3.23 12.59ZM5.5 9A0.8 0.8 0 0 1 6.3 8.2L6.3 8.2A0.8 0.8 0 0 1 7.1 9L7.1 12A0.8 0.8 0 0 1 6.3 12.8L6.3 12.8A0.8 0.8 0 0 1 5.5 12ZM8.9 9A0.8 0.8 0 0 1 9.7 8.2L9.7 8.2A0.8 0.8 0 0 1 10.5 9L10.5 12A0.8 0.8 0 0 1 9.7 12.8L9.7 12.8A0.8 0.8 0 0 1 8.9 12Z"/></>);

export const TrendingIcon = /* @__PURE__ */ createIcon("trending", <path fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" d="M1.75 11.75L5.9 7.6 8.9 10.1 13.75 4.5M9.9 4H14V8.1"/>);

export const UndoIcon = /* @__PURE__ */ createIcon("undo", <path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M5.75 2.75L2.5 6 5.75 9.25M3 6H9.75a3.75 3.75 0 0 1 0 7.5H6.5"/>);

export const UnlinkIcon = /* @__PURE__ */ createIcon("unlink", <><g opacity=".46"><g transform="rotate(-45 8 8)"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M6.75 5H4.5a3 3 0 0 0 0 6H6.75"/><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M9.25 5H11.5a3 3 0 0 1 0 6H9.25"/></g></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M3 3L13 13"/></>);

export const UploadIcon = /* @__PURE__ */ createIcon("upload", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M3.25 13.75H12.75"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M8 9.75V2.75M4.5 6.1L8 2.6 11.5 6.1"/></>);

export const UsageIcon = /* @__PURE__ */ createIcon("usage", <><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M3.2 12.8A6.2 6.2 0 1 1 12.8 12.8"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M8 9L10.9 5.6"/><path fill="currentColor" d="M6 9.2a2 2 0 1 0 4 0a2 2 0 1 0 -4 0Z"/></>);

export const UserAddIcon = /* @__PURE__ */ createIcon("user-add", <><g opacity=".46"><path fill="currentColor" d="M2.84 4.5a3.06 3.06 0 1 0 6.12 0a3.06 3.06 0 1 0 -6.12 0Z"/><path fill="currentColor" d="M0.5 12A3 3 0 0 1 3.5 9L8.3 9A3 3 0 0 1 11.3 12L11.3 13.1A1.9 1.9 0 0 1 9.4 15L2.4 15A1.9 1.9 0 0 1 0.5 13.1Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M12.6 4.35V8.65M10.45 6.5H14.75"/></>);

export const UserIcon = /* @__PURE__ */ createIcon("user", <><path fill="currentColor" d="M4.6 4.5a3.4 3.4 0 1 0 6.8 0a3.4 3.4 0 1 0 -6.8 0Z"/><path fill="currentColor" d="M2 12A3 3 0 0 1 5 9L11 9A3 3 0 0 1 14 12L14 13.1A1.9 1.9 0 0 1 12.1 15L3.9 15A1.9 1.9 0 0 1 2 13.1Z"/></>);

export const UserRemoveIcon = /* @__PURE__ */ createIcon("user-remove", <><g opacity=".46"><path fill="currentColor" d="M2.84 4.5a3.06 3.06 0 1 0 6.12 0a3.06 3.06 0 1 0 -6.12 0Z"/><path fill="currentColor" d="M0.5 12A3 3 0 0 1 3.5 9L8.3 9A3 3 0 0 1 11.3 12L11.3 13.1A1.9 1.9 0 0 1 9.4 15L2.4 15A1.9 1.9 0 0 1 0.5 13.1Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M10.45 6.5H14.75"/></>);

export const VideoIcon = /* @__PURE__ */ createIcon("video", <><g opacity=".46"><path fill="currentColor" d="M11.58 2.18A0.69 0.69 0 0 1 12.07 1L12.85 1A0.9 0.9 0 0 1 13.75 1.9L13.75 2.67A0.69 0.69 0 0 1 12.57 3.17Z"/></g><path fill="currentColor" fillRule="evenodd" d="M2.25 4A3 3 0 0 1 5.25 1L7.97 1A0.8 0.8 0 0 1 8.53 1.23L13.52 6.22A0.8 0.8 0 0 1 13.75 6.78L13.75 12A3 3 0 0 1 10.75 15L5.25 15A3 3 0 0 1 2.25 12ZM5.9 7.96A0.7 0.7 0 0 1 6.97 7.36L10.44 9.5A0.7 0.7 0 0 1 10.44 10.7L6.97 12.84A0.7 0.7 0 0 1 5.9 12.24Z"/></>);

export const VolumeIcon = /* @__PURE__ */ createIcon("volume", <><path fill="currentColor" d="M0.75 6.85A1.6 1.6 0 0 1 2.35 5.25L3.89 5.25A0.3 0.3 0 0 0 4.08 5.18L6.89 2.94A1.3 1.3 0 0 1 9 3.95L9 12.05A1.3 1.3 0 0 1 6.89 13.06L4.08 10.82A0.3 0.3 0 0 0 3.89 10.75L2.35 10.75A1.6 1.6 0 0 1 0.75 9.15Z"/><g opacity=".46"><path fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" d="M12 4.4A5 5 0 0 1 12 11.6"/></g></>);

export const WarningIcon = /* @__PURE__ */ createIcon("warning", <path fill="currentColor" fillRule="evenodd" d="M6.33 2.45A1.9 1.9 0 0 1 9.67 2.45L14.86 11.94A1.9 1.9 0 0 1 13.19 14.75L2.81 14.75A1.9 1.9 0 0 1 1.14 11.94ZM6.95 5.95A1.05 1.05 0 0 1 8 4.9L8 4.9A1.05 1.05 0 0 1 9.05 5.95L9.05 8.55A1.05 1.05 0 0 1 8 9.6L8 9.6A1.05 1.05 0 0 1 6.95 8.55ZM6.85 11.8a1.15 1.15 0 1 0 2.3 0a1.15 1.15 0 1 0 -2.3 0Z"/>);

export const WrenchIcon = /* @__PURE__ */ createIcon("wrench", <g transform="rotate(45 8 8)"><path fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" d="M5.9 1.2A3.6 3.6 0 1 0 10.1 1.2"/><path fill="none" stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" d="M8 8V14"/></g>);

export const ZoomInIcon = /* @__PURE__ */ createIcon("zoom-in", <><g opacity=".46"><path fill="currentColor" d="M3 7a4 4 0 1 0 8 0a4 4 0 1 0 -8 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M2.25 7a4.75 4.75 0 1 0 9.5 0a4.75 4.75 0 1 0 -9.5 0Z"/><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M11.2 11.2L13.5 13.5"/><path fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" d="M7 5V9M5 7H9"/></>);

export const ZoomOutIcon = /* @__PURE__ */ createIcon("zoom-out", <><g opacity=".46"><path fill="currentColor" d="M3 7a4 4 0 1 0 8 0a4 4 0 1 0 -8 0Z"/></g><path fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" d="M2.25 7a4.75 4.75 0 1 0 9.5 0a4.75 4.75 0 1 0 -9.5 0Z"/><path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" d="M11.2 11.2L13.5 13.5"/><path fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" d="M5 7H9"/></>);

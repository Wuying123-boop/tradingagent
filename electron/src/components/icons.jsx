// 线性图标集：18x18 视窗、1.6px 描边、圆角端点，贴合极简线性与扁平风格。
import React from "react";

function make(pathContent) {
  return function Icon({ size = 16, strokeWidth = 1.6, className }) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 18 18"
        fill="none"
        stroke="currentColor"
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
        className={className}
        aria-hidden="true"
      >
        {pathContent}
      </svg>
    );
  };
}

export const LogoMark = ({ size = 18 }) => (
  <svg width={size} height={size} viewBox="0 0 18 18" fill="none" stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M2.5 12.5 6 8l3 2.5 4-5 2.5 3" />
    <circle cx="15.5" cy="4.5" r="1" fill="currentColor" stroke="none" />
  </svg>
);

export const RunIcon = make(
  <>
    <circle cx="9" cy="9" r="6.5" />
    <path d="M7.5 6.5v5l4-2.5z" fill="currentColor" stroke="none" />
  </>
);

export const HistoryIcon = make(
  <>
    <circle cx="9" cy="9" r="6.5" />
    <path d="M9 5.5V9l2.5 1.6" />
  </>
);

export const SettingsIcon = make(
  <>
    <circle cx="9" cy="9" r="2.4" />
    <path d="M9 2.5v2M9 13.5v2M2.5 9h2M13.5 9h2M4.7 4.7l1.4 1.4M11.9 11.9l1.4 1.4M13.3 4.7l-1.4 1.4M6.1 11.9l-1.4 1.4" />
  </>
);

export const TickerIcon = make(
  <>
    <path d="M3 13V5.5A1.5 1.5 0 0 1 4.5 4h9A1.5 1.5 0 0 1 15 5.5V13" />
    <path d="M2.5 13h13v1a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1z" />
    <path d="M6 8.5l2 2 3.5-3.5" />
  </>
);

export const CalendarIcon = make(
  <>
    <rect x="3" y="4" width="12" height="11" rx="1.5" />
    <path d="M3 7.5h12M6.5 2.5v3M11.5 2.5v3" />
  </>
);

export const FolderIcon = make(
  <>
    <path d="M2.5 5.5a1 1 0 0 1 1-1h3l1.5 2h6.5a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1z" />
  </>
);

export const KeyIcon = make(
  <>
    <circle cx="6.5" cy="9" r="3" />
    <path d="M9.5 9h6M13 9v2.5M15.5 9v1.8" />
  </>
);

export const RefreshIcon = make(
  <>
    <path d="M14.5 9a5.5 5.5 0 1 1-1.6-3.9" />
    <path d="M14.7 2.8v2.9h-2.9" />
  </>
);

export const ExternalIcon = make(
  <>
    <path d="M7.5 4.5h-3v9h9v-3" />
    <path d="M10.5 3.5h4v4" />
    <path d="M14.5 3.5 8.8 9.2" />
  </>
);

export const EyeIcon = make(
  <>
    <path d="M2.5 9s2.3-4 6.5-4 6.5 4 6.5 4-2.3 4-6.5 4-6.5-4-6.5-4z" />
    <circle cx="9" cy="9" r="1.8" />
  </>
);

export const EyeOffIcon = make(
  <>
    <path d="M4 4.8 14.2 13.4" />
    <path d="M7 5.4A6.6 6.6 0 0 1 9 5c4.2 0 6.5 4 6.5 4a11.6 11.6 0 0 1-1.9 2.4M5.3 6.6A11 11 0 0 0 2.5 9s2.3 4 6.5 4a6.4 6.4 0 0 0 2-.3" />
  </>
);

export const XIcon = make(<path d="M4.5 4.5l9 9M13.5 4.5l-9 9" />);

export const ChevronIcon = make(<path d="M6 4.5 10.5 9 6 13.5" />);

export const CheckIcon = make(<path d="M3.5 9.5l3.5 3.5 7-8" />);

export const AlertIcon = make(
  <>
    <circle cx="9" cy="9" r="6.5" />
    <path d="M9 5.8v4" />
    <circle cx="9" cy="12.4" r="0.2" fill="currentColor" />
  </>
);

export const LoginIcon = make(
  <>
    <path d="M7 3.5H4.5v11H7" />
    <path d="M10.5 6 13.5 9l-3 3" />
    <path d="M13.5 9H7.5" />
  </>
);

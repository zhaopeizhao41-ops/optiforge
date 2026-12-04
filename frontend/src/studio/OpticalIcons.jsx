import React from 'react';

/**
 * 统一 1.5px 几何线条光学仪器图标集（24×24 视图框，遵循精密光学装配图几何风格）。
 */
export function OptiForgeBrandIcon({ size = 18, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M 12.95 4.45 A 7.6 7.6 0 0 1 12.95 19.55 Q 15.1 16.9 16.05 14.35 A 4.4 4.4 0 0 0 8.5 9.65 Q 9.95 6.4 12.95 4.45 Z"
        fill="currentColor"
      />
      <path
        d="M 12.95 4.45 A 7.6 7.6 0 0 1 12.95 19.55 Q 15.1 16.9 16.05 14.35 A 4.4 4.4 0 0 0 8.5 9.65 Q 9.95 6.4 12.95 4.45 Z"
        fill="currentColor"
        transform="rotate(180 12 12)"
      />
      <circle cx="12" cy="12" r="2.1" fill="#2F6396" />
    </svg>
  );
}

export function LensMarkIcon({ size = 16, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M2 12h4.5M17.5 12H22" opacity="0.45" />
      <path d="M9.5 4.5C7 8 7 16 9.5 19.5c2-3.5 2-11.5 0-15z" />
      <path d="M14.5 5.5c2 3.2 2 9.8 0 13-1.4-2.5-1.4-10.5 0-13z" />
      <circle cx="12" cy="12" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function WavefrontMarkIcon({ size = 15, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M6.5 14.5c2.2-5 8.8-5 11 0" />
      <path d="M8.5 10c2-2.2 5-2.2 7 0" opacity="0.7" />
      <path d="M12 3v18M3 12h18" opacity="0.22" />
    </svg>
  );
}

export function ApertureStopIcon({ size = 15, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M14.3 8L20 17.8M9.7 8h11.3M7.4 12l5.7-9.8M9.7 16L4 6.2M14.3 16H3M16.6 12l-5.7 9.8" opacity="0.82" />
    </svg>
  );
}

export function RayBundleIcon({ size = 14, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M3 6h6.5L21 12" />
      <path d="M3 12h18" opacity="0.55" />
      <path d="M3 18h6.5L21 12" />
      <path d="M10 4v16" opacity="0.35" strokeDasharray="2 2" />
    </svg>
  );
}

export function MtfCurveIcon({ size = 15, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M4 4v16h16" />
      <path d="M4 6c4.5 0 7 4 16 14" opacity="0.32" strokeDasharray="2.5 2.5" />
      <path d="M4 6c3.8 1.5 7 9.5 14 14" />
    </svg>
  );
}

export function BlueprintMarkIcon({ size = 15, className = '' }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M14 3.5H7a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5L14 3.5z" />
      <path d="M14 3.5V8.5h5" />
      <path d="M8.5 13h7M8.5 16.5h4.5" opacity="0.72" />
    </svg>
  );
}

export function OpticalNodeGlyph({ id, size = 14, className = '' }) {
  if (id === 'requirements') return <ApertureStopIcon size={size} className={className} />;
  if (id === 'proposal') return <LensMarkIcon size={size} className={className} />;
  if (id === 'milestones') return <WavefrontMarkIcon size={size} className={className} />;
  if (id === 'deliverables') return <BlueprintMarkIcon size={size} className={className} />;
  return <MtfCurveIcon size={size} className={className} />;
}

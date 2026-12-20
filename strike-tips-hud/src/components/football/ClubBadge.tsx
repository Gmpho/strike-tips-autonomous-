import React, { useState } from 'react';

interface ClubBadgeProps {
  name: string;
  code: string;
  primaryColor: string;
  accentColor: string;
  logoUrl?: string;
  size?: 'xs' | 'sm' | 'md' | 'lg';
  variant?: 'team' | 'league';
}

const SIZE_MAP = {
  xs: { box: 'w-4 h-4', text: 'text-[7px]', radius: 'rounded' },
  sm: { box: 'w-6 h-6', text: 'text-[9px]', radius: 'rounded-md' },
  md: { box: 'w-8 h-8', text: 'text-[10px]', radius: 'rounded-lg' },
  lg: { box: 'w-11 h-11', text: 'text-xs', radius: 'rounded-xl' },
} as const;

export const ClubBadge: React.FC<ClubBadgeProps> = ({
  name,
  code,
  primaryColor,
  accentColor,
  logoUrl,
  size = 'sm',
  variant = 'team',
}) => {
  const [failed, setFailed] = useState(false);
  const spec = SIZE_MAP[size];
  const showImage = Boolean(logoUrl) && !failed;

  if (showImage) {
    return (
      <span
        className={`${spec.box} ${spec.radius} inline-flex items-center justify-center shrink-0 overflow-hidden bg-white/95 dark:bg-white/90 p-0.5 border border-theme`}
        title={name}
      >
        <img
          src={logoUrl}
          alt={name}
          referrerPolicy="no-referrer"
          loading="lazy"
          onError={() => setFailed(true)}
          className="w-full h-full object-contain"
        />
      </span>
    );
  }

  // Zero-broken-image SVG monogram crest fallback
  if (variant === 'league') {
    return (
      <span
        className={`${spec.box} ${spec.radius} inline-flex items-center justify-center shrink-0 font-bold tracking-tight ${spec.text} text-white select-none border border-white/15`}
        style={{
          background: `linear-gradient(135deg, ${primaryColor} 0%, ${accentColor} 100%)`,
        }}
        aria-label={`${name} badge`}
        title={name}
      >
        {code.slice(0, 3)}
      </span>
    );
  }

  return (
    <span
      className={`${spec.box} inline-flex items-center justify-center shrink-0 select-none relative`}
      title={name}
      aria-label={`${name} crest`}
    >
      <svg viewBox="0 0 32 32" className="w-full h-full" aria-hidden="true">
        <path
          d="M16 2 L28 6 V15.5 C28 22.8 22.7 27.6 16 30 C9.3 27.6 4 22.8 4 15.5 V6 Z"
          fill={primaryColor}
          stroke={accentColor}
          strokeWidth="2"
        />
        <path
          d="M16 4.5 L25.5 7.7 V15.3 C25.5 21.1 21.3 25.1 16 27.2"
          fill={accentColor}
          fillOpacity="0.2"
        />
      </svg>
      <span
        className={`absolute inset-0 flex items-center justify-center font-bold tracking-tight text-white ${spec.text}`}
        style={{ textShadow: '0 1px 2px rgba(0,0,0,0.65)' }}
      >
        {code.slice(0, 3)}
      </span>
    </span>
  );
};

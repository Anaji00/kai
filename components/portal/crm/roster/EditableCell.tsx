"use client";

import React, { useState } from "react";

/** A cell that saves when you leave it or press Enter, not on every key. Escape restores the saved value. */
export default function EditableCell({
  value,
  onCommit,
  label,
  type = "text",
  placeholder,
  className,
}: {
  value: string;
  onCommit: (value: string) => void;
  label: string;
  type?: "text" | "number";
  placeholder?: string;
  className: string;
}) {
  // Null until something is typed, so a value that changes meanwhile is never written back over.
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type={type}
      aria-label={label}
      placeholder={placeholder}
      value={draft ?? value}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        if (draft !== null && draft.trim() !== value.trim()) onCommit(draft.trim());
        setDraft(null);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          e.stopPropagation();
          setDraft(null);
        }
      }}
      className={className}
    />
  );
}

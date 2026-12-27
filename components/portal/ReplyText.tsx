import React from "react";

/** The assistant's reply: **bold** words, and lines that start with a dash or a number as a list. */
export default function ReplyText({ text }: { text: string }) {
  return (
    <>
      {text.split("\n").map((line, i) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={i} className="h-2" />;
        const bullet = /^[-•]\s+/.test(trimmed);
        const parts = (bullet ? trimmed.replace(/^[-•]\s+/, "") : line).split(/(\*\*[^*]+\*\*)/g).map((part, j) =>
          part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
            <strong key={j} className="font-semibold text-[#2D3E35]">
              {part.slice(2, -2)}
            </strong>
          ) : (
            part
          )
        );
        if (!bullet) return <p key={i}>{parts}</p>;
        return (
          <div key={i} className="flex gap-2 pl-1">
            <span className="text-[#C07D63] shrink-0">&bull;</span>
            <span>{parts}</span>
          </div>
        );
      })}
    </>
  );
}

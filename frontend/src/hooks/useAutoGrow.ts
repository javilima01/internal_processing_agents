import { useLayoutEffect, type RefObject } from "react";

/** Keeps a textarea sized to its content, up to a maximum height. */
export function useAutoGrow(
  value: string,
  ref: RefObject<HTMLTextAreaElement | null>,
  maxHeight = 220,
): void {
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    element.style.height = "0px";
    const next = Math.min(element.scrollHeight, maxHeight);
    element.style.height = `${next}px`;
    element.style.overflowY = element.scrollHeight > maxHeight ? "auto" : "hidden";
  }, [value, ref, maxHeight]);
}

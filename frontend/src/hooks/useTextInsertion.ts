import { useRef, useCallback, type Dispatch, type SetStateAction } from "react";

export function useTextInsertion(setValue: Dispatch<SetStateAction<string>>) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const insertAt = useCallback(
    (text: string) => {
      const el = textareaRef.current;
      if (!el) {
        setValue((v) => v + text);
        return;
      }
      const start = el.selectionStart ?? el.value.length;
      const end = el.selectionEnd ?? el.value.length;
      setValue((v) => v.slice(0, start) + text + v.slice(end));
      requestAnimationFrame(() => {
        const cur = textareaRef.current;
        if (!cur) return;
        cur.focus();
        const novaPos = start + text.length;
        cur.setSelectionRange(novaPos, novaPos);
      });
    },
    [setValue],
  );

  return { textareaRef, insertAt };
}

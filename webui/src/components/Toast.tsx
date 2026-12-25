import { createContext, use, useCallback, useRef, useState, type ReactNode } from "react";

const ToastContext = createContext<(text: string) => void>(() => {});

/** Shows a short message at the foot of the page for a moment. */
export const useToast = () => use(ToastContext);

export function Toasts({ children }: { children: ReactNode }) {
  const [text, setText] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const toast = useCallback((next: string) => {
    clearTimeout(timer.current);
    setText(next);
    timer.current = setTimeout(() => setText(""), 4000);
  }, []);
  return (
    <ToastContext value={toast}>
      {children}
      <p
        role="status"
        className="fixed bottom-[calc(1.25rem+var(--tabs)+env(safe-area-inset-bottom))] left-1/2 z-1 w-max max-w-[calc(100%-2rem)] -translate-x-1/2 rounded-new-control bg-text px-[0.9rem] py-[0.6rem] wrap-anywhere text-bg empty:hidden motion-safe:animate-fade"
      >
        {text}
      </p>
    </ToastContext>
  );
}

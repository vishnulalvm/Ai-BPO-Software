/**
 * Entrances: what comes on the screen for the first time moves in, and after that it is simply there. Without
 * this every change of tab would play them again, because a page is drawn anew when it is opened.
 *
 * An element is given `data-entering={firstTime(key)}` and its animation as `entering:animate-…` (index.css). The
 * key says what is shown, not where in the list: a task that arrives later still moves in, once.
 * It is remembered until Opsdesk is closed or loaded again.
 */
const shown = new Set<string>();

/** For `data-entering`: the key while this has not been seen moving in, then nothing. */
export const firstTime = (key: string) => (shown.has(key) ? undefined : key);

/** Remembers each entrance that has played to its end. Answers with a function that stops it. */
export function rememberEntrances(): () => void {
  const ended = ({ target }: AnimationEvent) => {
    // An icon inside it may have an animation of its own: only the element that moves in counts.
    if (!(target instanceof HTMLElement || target instanceof SVGElement) || !target.dataset.entering) return;
    shown.add(target.dataset.entering);
    // Taken off here and not at the next drawing: one that is hidden and shown again would play it once more.
    delete target.dataset.entering;
  };
  document.addEventListener("animationend", ended);
  return () => document.removeEventListener("animationend", ended);
}

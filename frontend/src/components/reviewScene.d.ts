export function mountReview(
  host: HTMLElement,
  src: string,
  previous: string,
  report: (s: string) => void,
  thumbnail: (url: string) => void,
): {
  locate: (x: number, y: number) => string;
  reset: () => void;
  split: (v: number) => void;
  destroy: () => void;
};

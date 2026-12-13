/** Pause every animation while the Studio window is not the one in front.
 *
 *  WHY (2026-11-22): the owner's PC felt laggy with the Studio open. Measured: the page itself
 *  was idle (2% of its main thread, no task over 50 ms), but about a dozen endless animations -
 *  the working spinners, the ping dots, the pulses - made Chrome draw a new frame at the
 *  screen's full rate the whole time. The page sent 2 MB/s of paint to its GPU process and used
 *  24% of a core; with the animations paused, 0.03 MB/s and 6%. Moving them onto their own
 *  compositor layers changed nothing (2.03 MB/s), so the frames themselves are the cost.
 *
 *  So they stop whenever the window is behind another program, minimised or hidden, and carry on
 *  where they were the moment it is in front again. Nothing changes while you look at it. A game
 *  in front no longer shares the GPU with a spinner nobody can see. */
export function installIdleMotion(): void {
  const root = document.documentElement;
  const apply = () => {
    const away = document.hidden || !document.hasFocus();
    root.classList.toggle("studio-away", away);
  };
  window.addEventListener("blur", apply);
  window.addEventListener("focus", apply);
  document.addEventListener("visibilitychange", apply);
  apply();
}

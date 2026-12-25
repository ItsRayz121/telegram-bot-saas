// Opened from the iPhone/iPad home screen. Only iOS has navigator.standalone, and it is true
// only there: not in Safari, in Telegram, on Android or on a computer.
export const isIosHomeScreenApp = () =>
  typeof navigator !== 'undefined' && navigator.standalone === true;

// iOS draws a home-screen app under the clock and battery. The class turns on the rules in
// index.css ("iPhone home-screen app") that keep the page below them.
export function markIosHomeScreenApp() {
  if (isIosHomeScreenApp()) document.documentElement.classList.add('ios-app');
}

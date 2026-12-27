// Shown while the browser editor loads. Without it the page is just black until everything has arrived.
(() => {
  const box = document.getElementById('loading'), say = document.getElementById('loading-text'), begin = Date.now();
  let files = 0, done = 0, failed = '';
  const real = window.fetch;
  window.fetch = async (...args) => {
    const url = String(args[0]?.url ?? args[0]);
    if (!/\/api\/editor\/[^/]+\/media\//.test(url)) return real(...args);
    files++;
    const reply = await real(...args);
    const blob = reply.blob.bind(reply);
    reply.blob = () => blob().then(b => { done++; return b; });
    return reply;
  };
  const wrong = e => { failed ||= String(e.reason?.message || e.message || 'a part of the editor could not be loaded'); };
  addEventListener('error', wrong, true);
  addEventListener('unhandledrejection', wrong);
  const clock = setInterval(() => {
    if (!box.isConnected || document.querySelector('#root button')) {
      clearInterval(clock);
      box.remove();
      window.fetch = real;
      removeEventListener('error', wrong, true);
      removeEventListener('unhandledrejection', wrong);
      return;
    }
    const seconds = Math.round((Date.now() - begin) / 1000);
    say.textContent = (files ? `Loading your video: ${done} of ${files} files` : 'Loading the editor') + ` (${seconds} s)`
      + (seconds > 20 ? '. The first time takes longest; after that it opens faster.' : '')
      + (failed && seconds > 5 ? ` Something went wrong: ${failed.slice(0, 200)}. Reload the page.` : '');
  }, 500);
})();

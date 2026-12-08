// Builds the app for the e2e run. The API host is the real one, but every request to it
// is answered by a stub in e2e/helpers.js, so the tests never reach production.
const { spawnSync } = require('child_process');
const r = spawnSync('node', ['scripts/build.js'], {
  stdio: 'inherit', shell: true,
  env: { ...process.env, CI: 'false', REACT_APP_API_URL: 'https://api.telegizer.com',
    REACT_APP_GUILDIZER_API_URL: 'https://guild-api.telegizer.com' },
});
process.exit(r.status === null ? 1 : r.status);

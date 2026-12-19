import { getDuckDbLogLevel, initApplication, initDuckdbVersion } from './App/App.js';
import { isServedByQueryService } from './DataSource/remote/RemoteDiscovery.js';
import { showErrorDialog } from './ErrorDialog/ErrorDialog.js';
import { setDatabase } from './DataSource/duckdb/database.js';
import { duckDbLibraryUrl, tablerIconsFontUrl } from './version.js';

window.addEventListener('unhandledrejection', (event) => {
  console.error('Unhandled promise rejection:', event.reason);
  const message = event.reason?.message ?? String(event.reason);
  showErrorDialog({ title: 'Unexpected error', description: message });
  event.preventDefault();
});

// Preload the tabler icons font
const preloadLink = document.createElement('link');
preloadLink.setAttribute('rel', 'preload');
preloadLink.setAttribute('as', 'font');
preloadLink.setAttribute('href', tablerIconsFontUrl);
preloadLink.setAttribute('crossorigin', 'true');
document.head.appendChild(preloadLink);

// Insert the @font-face rule for tabler icons
try {
  document.styleSheets[0]?.insertRule(`
    @font-face {
      font-family: "tabler-icons";
      font-style: normal;
      font-weight: 400;
      font-display: block;
      src: url("${tablerIconsFontUrl}") format("woff2");
    }
  `);
} catch (error) {
  console.warn('Unable to register tabler-icons font-face rule.', error);
}

const ENGINE_IMPORT_TIMEOUT_MS = 15000;

function importWithTimeout(url, timeoutMs) {
  let timer;
  const timeout = new Promise((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error(`Timed out loading ${url}`)), timeoutMs);
  });
  return Promise.race([import(/* @vite-ignore */ url), timeout]).finally(() => clearTimeout(timer));
}

async function initLocalEngine() {
  // A blocked CDN often stalls instead of failing, so give up after a while.
  const duckdb = await importWithTimeout(duckDbLibraryUrl, ENGINE_IMPORT_TIMEOUT_MS);
  const JSDELIVR_BUNDLES = duckdb.getJsDelivrBundles();
  const bundle = await duckdb.selectBundle(JSDELIVR_BUNDLES);

  const workerUrl = URL.createObjectURL(
    new Blob([`importScripts("${bundle.mainWorker}");`], { type: 'text/javascript' })
  );
  const worker = new Worker(workerUrl);
  const loglevel = getDuckDbLogLevel(duckdb);
  console.warn(
    `Creating DuckDb Console Logger with level ${loglevel} (${duckdb.getLogLevelLabel(loglevel)}).`
  );
  const logger = new duckdb.ConsoleLogger(loglevel);

  const db = new duckdb.AsyncDuckDB(logger, worker);
  URL.revokeObjectURL(workerUrl);

  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  const connection = await db.connect();

  setDatabase(duckdb, db, connection);
}

// DuckDB-WASM is loaded from a CDN. Without it (offline or a restricted
// network) local files cannot be read, but datasets served by QueryService
// still work.
function localEngineUnavailable(error) {
  console.warn('DuckDB-WASM could not be loaded; local files are unavailable.', error);
  document.body.setAttribute('data-local-engine', 'unavailable');
}

let engineError;
try {
  if (await isServedByQueryService(document.location.origin, document.location.protocol)) {
    // Served datasets need no in-browser engine: start now, load it behind.
    initLocalEngine().then(initDuckdbVersion, localEngineUnavailable);
  }
  else {
    engineError = await initLocalEngine().then(() => undefined, (error) => error);
  }

  await initApplication();
  if (engineError) {
    // Without QueryService behind the page, local files are all there is: say so.
    localEngineUnavailable(engineError);
    showErrorDialog({
      title: 'Local files are unavailable',
      description: `DuckDB-WASM could not be loaded: ${engineError?.message || String(engineError)}`
    });
  }
} catch (error) {
  document.body.setAttribute('aria-busy', false);
  console.error(error);
  try {
    showErrorDialog({
      title: 'Application startup failed',
      description: error?.message || String(error)
    });
  } catch (dialogError) {
    console.error('Failed to show startup error dialog.', dialogError);
  }
} finally {
  document.body.setAttribute('aria-busy', false);
}

/**
 * AniVerse Shorts Generator — proceso principal de Electron.
 *
 * Responsabilidades:
 *  1. Arrancar el backend FastAPI local (127.0.0.1) como proceso hijo.
 *  2. Esperar a que /api/health responda antes de mostrar la ventana.
 *  3. Cargar la interfaz: Vite (desarrollo) o frontend/dist (producción).
 *  4. Ofrecer el selector nativo de archivos (ruta REAL) vía preload.
 *  5. Detener el backend al salir (taskkill /T en Windows).
 *
 * Seguridad:
 *  - contextIsolation: true, nodeIntegration: false, sandbox: true.
 *  - La ventana solo carga contenido local (localhost / archivo local).
 *  - Sin telemetría ni conexiones salientes.
 *
 * Modos:
 *  - Desarrollo:  pnpm dev   (equivalente a `electron . --dev`)
 *  - Producción:  pnpm start (requiere frontend/dist construido)
 *  - Instalada:   todo va dentro (motor, FFmpeg e interfaz en resources/)
 *  - Humo (CI):   ANIVERSE_SMOKE=1  → imprime ANIVERSE_SMOKE_OK y sale.
 */

const { app, BrowserWindow, dialog, ipcMain } = require("electron");
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");

const DEV =
  process.argv.includes("--dev") || process.env.ANIVERSE_DEV === "1";
const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = Number(process.env.ANIVERSE_PORT || 8791);
const BACKEND_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}`;
const VITE_URL = process.env.ELECTRON_START_URL || "http://localhost:5173";

const PROJECT_ROOT = path.join(__dirname, "..");
const BACKEND_DIR = path.join(PROJECT_ROOT, "backend");
const EXE = process.platform === "win32" ? ".exe" : "";
/** Rutas de la aplicación instalada (null al ejecutar desde el código). */
const BUNDLE = app.isPackaged
  ? {
      backend: path.join(process.resourcesPath, "backend", `aniverse-backend${EXE}`),
      ffmpeg: path.join(process.resourcesPath, "ffmpeg", "bin", `ffmpeg${EXE}`),
      ffprobe: path.join(process.resourcesPath, "ffmpeg", "bin", `ffprobe${EXE}`),
      page: path.join(process.resourcesPath, "frontend", "index.html"),
    }
  : null;

// Las versiones anteriores guardaban los datos con el nombre del paquete.
const legacyData = path.join(app.getPath("appData"), "aniverse-desktop");
if (
  !fs.existsSync(path.join(app.getPath("userData"), "aniverse.db")) &&
  fs.existsSync(path.join(legacyData, "aniverse.db"))
) {
  app.setPath("userData", legacyData);
}

/** @type {BrowserWindow | null} */
let mainWindow = null;
/** @type {import('node:child_process').ChildProcess | null} */
let backendProcess = null;
let quitting = false;

if (!app.requestSingleInstanceLock()) {
  app.quit();
}

function resolvePython() {
  // Orden: ANIVERSE_PYTHON → venv del proyecto → python del PATH.
  const candidates = [
    process.env.ANIVERSE_PYTHON,
    path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe"),
    path.join(BACKEND_DIR, ".venv", "bin", "python"),
  ].filter(Boolean);
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return "python";
}

const mobileFile = () => path.join(app.getPath("userData"), "mobile.json");

function readMobile() {
  try {
    const saved = JSON.parse(fs.readFileSync(mobileFile(), "utf8"));
    if (typeof saved.code === "string" && saved.code.length >= 10) {
      return { enabled: saved.enabled === true, code: saved.code };
    }
  } catch {
    // Primera vez o archivo dañado: desactivado y con código nuevo.
  }
  // Sin 0/O ni 1/I: se escribe a mano en el teléfono.
  const letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const code = Array.from({ length: 10 }, () => letters[crypto.randomInt(letters.length)]).join("");
  return { enabled: false, code: `${code.slice(0, 5)}-${code.slice(5)}` };
}

function startBackend() {
  const command = BUNDLE ? BUNDLE.backend : resolvePython();
  const env = { ...process.env, ANIVERSE_PORT: String(BACKEND_PORT), PYTHONUTF8: "1" };
  if (BUNDLE) {
    env.ANIVERSE_FFMPEG_PATH = BUNDLE.ffmpeg;
    env.ANIVERSE_FFPROBE_PATH = BUNDLE.ffprobe;
  }
  const mobile = readMobile();
  env.ANIVERSE_HOST = mobile.enabled ? "0.0.0.0" : BACKEND_HOST;
  if (mobile.enabled) env.ANIVERSE_LAN_TOKEN = mobile.code;
  else delete env.ANIVERSE_LAN_TOKEN;
  // Datos por usuario (siempre escribible) salvo override explícito.
  if (!env.ANIVERSE_DATA_DIR) {
    env.ANIVERSE_DATA_DIR = app.getPath("userData");
  }
  // Modelos de análisis: si el proyecto ya los tiene descargados (ejecución
  // desde código fuente), el escritorio los comparte; si no, cada
  // instalación descarga los suyos en su directorio de datos.
  if (!BUNDLE && !env.ANIVERSE_MODELS_DIR) {
    const projectModels = path.join(PROJECT_ROOT, "data", "models");
    if (fs.existsSync(path.join(projectModels, "transnetv2", "transnetv2.onnx"))) {
      env.ANIVERSE_MODELS_DIR = projectModels;
    }
  }
  console.log(`[aniverse] backend: ${command} (puerto ${BACKEND_PORT})`);
  const child = spawn(
    command,
    BUNDLE ? [] : ["run.py"],
    {
      cwd: BUNDLE ? path.dirname(BUNDLE.backend) : BACKEND_DIR,
      env,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    }
  );
  backendProcess = child;
  child.stdout?.on("data", (chunk) => process.stdout.write(`[backend] ${chunk}`));
  child.stderr?.on("data", (chunk) => process.stderr.write(`[backend] ${chunk}`));
  // Al reiniciar, el proceso viejo no debe borrar la referencia al nuevo.
  const forget = () => {
    if (backendProcess === child) backendProcess = null;
  };
  // Sin este manejador, un ejecutable inexistente cerraría la aplicación.
  child.on("error", (error) => {
    console.error("[aniverse] no se pudo ejecutar el backend:", error.message);
    forget();
  });
  child.on("exit", (code) => {
    console.log(`[aniverse] backend terminó (código ${code})`);
    forget();
  });
}

function stopBackend() {
  if (!backendProcess) return;
  const proc = backendProcess;
  backendProcess = null;
  try {
    if (process.platform === "win32" && proc.pid) {
      // Mata el árbol completo (uvicorn puede reenviar señales).
      spawn("taskkill", ["/pid", String(proc.pid), "/T", "/F"], {
        windowsHide: true,
        stdio: "ignore",
      });
    } else {
      proc.kill("SIGTERM");
    }
  } catch (error) {
    console.error("[aniverse] no se pudo detener el backend:", error);
  }
}

/** ¿Hay trabajos en marcha? Reiniciar el motor los perdería. */
function hasActiveTasks() {
  return new Promise((resolve) => {
    http
      .get(`${BACKEND_URL}/api/tasks?limit=50`, (response) => {
        let body = "";
        response.on("data", (chunk) => (body += chunk));
        response.on("end", () => {
          try {
            resolve(JSON.parse(body).items.some((task) => ["queued", "running"].includes(task.status)));
          } catch {
            resolve(false);
          }
        });
      })
      .on("error", () => resolve(false));
  });
}

async function restartBackend() {
  const old = backendProcess;
  if (old) {
    const ended = new Promise((resolve) => old.once("exit", resolve));
    stopBackend();
    await Promise.race([ended, new Promise((resolve) => setTimeout(resolve, 10000))]);
  }
  startBackend();
  await waitForBackend();
}

// La primera vez, el antivirus revisa el motor y puede tardar.
function waitForBackend(timeoutMs = 120000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      const request = http.get(`${BACKEND_URL}/api/health`, (response) => {
        response.resume();
        if (response.statusCode === 200) {
          resolve();
        } else {
          retry();
        }
      });
      request.on("error", retry);
      request.setTimeout(1500, () => {
        request.destroy();
        retry();
      });
    };
    const retry = () => {
      if (!backendProcess) {
        reject(new Error("El motor se cerró al arrancar"));
      } else if (Date.now() > deadline) {
        reject(new Error("El backend no respondió a tiempo"));
      } else {
        setTimeout(attempt, 400);
      }
    };
    attempt();
  });
}

/** @type {BrowserWindow | null} */
let splash = null;

function showSplash() {
  splash = new BrowserWindow({
    width: 360, height: 160, frame: false, resizable: false, backgroundColor: "#0B0F1A",
    webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false },
  });
  const page =
    '<meta charset="utf-8"><body style="margin:0;height:100vh;display:grid;place-content:center;' +
    'text-align:center;background:#0B0F1A;color:#E8EDF7;font:16px system-ui"><b>AniVerse</b>' +
    '<p style="color:#97A3BB;margin:8px 0 0">Iniciando el motor…</p>';
  splash.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(page)}`);
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 1024,
    minHeight: 640,
    backgroundColor: "#0B0F1A",
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  mainWindow.once("ready-to-show", () => {
    splash?.destroy();
    splash = null;
    mainWindow?.show();
  });
  mainWindow.on("closed", () => {
    mainWindow = null;
  });

  if (DEV) {
    mainWindow.loadURL(VITE_URL);
    mainWindow.webContents.openDevTools({ mode: "detach" });
  } else {
    mainWindow.loadFile(
      BUNDLE ? BUNDLE.page : path.join(PROJECT_ROOT, "frontend", "dist", "index.html")
    );
  }

  // Modo prueba de humo (CI/verificación automática).
  if (process.env.ANIVERSE_SMOKE === "1") {
    mainWindow.webContents.on("did-finish-load", () => {
      setTimeout(() => {
        console.log("ANIVERSE_SMOKE_OK");
        app.quit();
      }, 1200);
    });
  }
}

ipcMain.handle("aniverse:pick-video", async () => {
  if (!mainWindow) return null;
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "Selecciona un episodio",
    properties: ["openFile"],
    filters: [
      { name: "Vídeos (MP4, MKV, AVI, MOV)", extensions: ["mp4", "mkv", "avi", "mov"] },
    ],
  });
  if (result.canceled || result.filePaths.length === 0) return null;
  return result.filePaths[0];
});

ipcMain.handle("aniverse:set-mobile-access", async (_event, enabled) => {
  if (await hasActiveTasks()) {
    throw new Error("Hay tareas en marcha: espera a que terminen o cancélalas primero.");
  }
  const next = { ...readMobile(), enabled: enabled === true };
  fs.writeFileSync(mobileFile(), JSON.stringify(next), { mode: 0o600 });
  await restartBackend();
});

ipcMain.handle("aniverse:pick-audio", async () => {
  if (!mainWindow) return null;
  const result = await dialog.showOpenDialog(mainWindow, {
    title: "Selecciona la música de fondo",
    properties: ["openFile"],
    filters: [
      { name: "Audio", extensions: ["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus"] },
    ],
  });
  return result.canceled ? null : (result.filePaths[0] ?? null);
});

app.on("second-instance", () => {
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

app.whenReady().then(async () => {
  showSplash();
  startBackend();
  try {
    await waitForBackend();
    console.log("[aniverse] backend listo en", BACKEND_URL);
  } catch (error) {
    console.error("[aniverse]", error);
    if (process.env.ANIVERSE_SMOKE === "1") {
      console.log("ANIVERSE_SMOKE_FAIL");
      app.exit(1);
      return;
    }
    dialog.showErrorBox(
      "AniVerse",
      "No se pudo iniciar el backend local.\n\n" +
        (BUNDLE ? "" : "Comprueba que el entorno virtual existe (backend/.venv). ") +
        `Comprueba que el puerto ${BACKEND_PORT} no está en uso y que el antivirus ` +
        `no lo bloquea.\n\n${String(error)}`
    );
  }
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  app.quit();
});

app.on("before-quit", () => {
  if (quitting) return;
  quitting = true;
  stopBackend();
});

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
 *  - Humo (CI):   ANIVERSE_SMOKE=1  → imprime ANIVERSE_SMOKE_OK y sale.
 */

const { app, BrowserWindow, dialog, ipcMain } = require("electron");
const { spawn } = require("node:child_process");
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

function startBackend() {
  const python = resolvePython();
  const env = { ...process.env };
  // Datos por usuario (siempre escribible) salvo override explícito.
  if (!env.ANIVERSE_DATA_DIR) {
    env.ANIVERSE_DATA_DIR = app.getPath("userData");
  }
  // Modelos de análisis: si el proyecto ya los tiene descargados (ejecución
  // desde código fuente), el escritorio los comparte; si no, cada
  // instalación descarga los suyos en su directorio de datos.
  if (!env.ANIVERSE_MODELS_DIR) {
    const projectModels = path.join(PROJECT_ROOT, "data", "models");
    if (fs.existsSync(path.join(projectModels, "faster-whisper-medium", "model.bin"))) {
      env.ANIVERSE_MODELS_DIR = projectModels;
    }
  }
  console.log(`[aniverse] backend: ${python} (puerto ${BACKEND_PORT})`);
  backendProcess = spawn(
    python,
    [
      "-m", "uvicorn", "app.main:create_app", "--factory",
      "--host", BACKEND_HOST,
      "--port", String(BACKEND_PORT),
    ],
    {
      cwd: BACKEND_DIR,
      env,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    }
  );
  backendProcess.stdout?.on("data", (chunk) =>
    process.stdout.write(`[backend] ${chunk}`)
  );
  backendProcess.stderr?.on("data", (chunk) =>
    process.stderr.write(`[backend] ${chunk}`)
  );
  // Sin este manejador, un Python inexistente cerraría la aplicación.
  backendProcess.on("error", (error) => {
    console.error("[aniverse] no se pudo ejecutar el backend:", error.message);
    backendProcess = null;
  });
  backendProcess.on("exit", (code) => {
    console.log(`[aniverse] backend terminó (código ${code})`);
    backendProcess = null;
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

function waitForBackend(timeoutMs = 30000) {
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
      if (Date.now() > deadline) {
        reject(new Error("El backend no respondió a tiempo"));
      } else {
        setTimeout(attempt, 400);
      }
    };
    attempt();
  });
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

  mainWindow.once("ready-to-show", () => mainWindow?.show());
  mainWindow.on("closed", () => {
    mainWindow = null;
  });

  if (DEV) {
    mainWindow.loadURL(VITE_URL);
    mainWindow.webContents.openDevTools({ mode: "detach" });
  } else {
    mainWindow.loadFile(
      path.join(PROJECT_ROOT, "frontend", "dist", "index.html")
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
        "Comprueba que el entorno virtual existe (backend/.venv) y que el " +
        `puerto ${BACKEND_PORT} no está en uso.\n\n${String(error)}`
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

# AniVerse Shorts Generator — Frontend

Interfaz de escritorio local (React + TypeScript + Vite) para el backend de AniVerse.
Tema oscuro con identidad azul/morado y toda la UI en español.

- Sin telemetría y sin llamadas a Internet: el único servidor con el que habla es el
  backend FastAPI local.
- Sin librerías de UI ni router externo: la navegación entre Dashboard, Biblioteca,
  Proyectos y Tareas se hace por estado (pestañas).

## Requisitos

- Node.js 24+ y pnpm 12+.
- El backend FastAPI local en ejecución (por defecto `http://127.0.0.1:8791`).

## Comandos

```bash
pnpm install   # instala dependencias
pnpm dev       # servidor de desarrollo en http://localhost:5173
pnpm build     # comprobación de tipos (tsc -b) + build de producción en dist/
pnpm preview   # sirve el build de producción
```

Comprobación extra de tipos: `pnpm exec tsc --noEmit`.

## URL del backend

- Por defecto: `http://127.0.0.1:8791`.
- Editable desde la app con el botón **Ajustes** de la barra superior.
- Se persiste en `localStorage` con la clave `aniverse.apiBase`.
- Si la app de escritorio (Electron) expone `window.aniverse.getBackendUrl()`, ese
  valor se adopta como base inicial (una sola vez) por encima del valor por defecto.

## Notas técnicas

- Las miniaturas se sirven directamente desde `GET /api/episodes/{id}/thumbnail`.
- El panel de Tareas se actualiza en vivo por SSE (`GET /api/tasks/stream`); si el
  navegador no puede mantener la conexión, cae automáticamente a sondeo cada 2 s.
- Todos los errores no-2xx del backend se normalizan en la clase `ApiError`
  (`code`/`message`) y se muestran en la interfaz con botón de reintento.

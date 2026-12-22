import { useCallback, useEffect, useState } from "react";
import { getApiBase, toApiError } from "../api/client";

interface Pairing {
  enabled: boolean;
  code: string | null;
  addresses: string[];
  qr: string | null;
}

/** Emparejamiento con la app Android: código, dirección y QR. */
export function MobileAccess() {
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const setAccess = window.aniverse?.setMobileAccess;

  const load = useCallback(async () => {
    try {
      const response = await fetch(`${getApiBase()}/api/mobile/pairing`);
      if (!response.ok) throw new Error("Este motor no admite el acceso desde el móvil.");
      setPairing((await response.json()) as Pairing);
    } catch (err) {
      setError(toApiError(err).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = async (enabled: boolean) => {
    if (!setAccess) return;
    setBusy(true);
    setError(null);
    try {
      await setAccess(enabled);
    } catch (err) {
      // Electron antepone su propio texto al mensaje original.
      setError(toApiError(err).message.replace(/^.*Error: /, ""));
    } finally {
      await load();
      setBusy(false);
    }
  };

  return (
    <div className="form-field">
      <label className="checkbox">
        <input
          type="checkbox"
          checked={pairing?.enabled ?? false}
          disabled={!setAccess || busy || !pairing}
          onChange={(event) => void toggle(event.target.checked)}
        />
        Acceso desde el móvil (misma red Wi‑Fi)
      </label>
      <p className="form-hint">
        {busy
          ? "Reiniciando el motor…"
          : setAccess
            ? "Permite ver, crear y descargar Shorts desde el teléfono. Actívalo solo en redes de confianza; si Windows pregunta, permite las redes privadas."
            : "Se activa desde la aplicación de escritorio."}
      </p>
      {pairing?.enabled && !busy && (
        <div className="mobile-pairing">
          {pairing.qr && <img src={pairing.qr} alt="Código QR para conectar el móvil" />}
          <div>
            {pairing.addresses.length === 0 ? (
              <p className="form-error">Este equipo no está conectado a ninguna red local.</p>
            ) : (
              <>
                <p>
                  Dirección: <strong>{pairing.addresses[0]}</strong>
                </p>
                {pairing.addresses.length > 1 && (
                  <p className="form-hint">Si no conecta, prueba: {pairing.addresses.slice(1).join(", ")}</p>
                )}
              </>
            )}
            <p>
              Código: <strong>{pairing.code}</strong>
            </p>
            <p className="form-hint">Escríbelos en la app Android, o escanea el QR para abrirlo en el navegador.</p>
          </div>
        </div>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

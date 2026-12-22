export {};

declare global {
  interface Window {
    /** Puente opcional de la app de escritorio Electron (puede no existir en navegador). */
    aniverse?: {
      pickVideo(): Promise<string | null>;
      /** Selector nativo de música (ausente en versiones anteriores). */
      pickAudio?(): Promise<string | null>;
      getBackendUrl(): string | null;
      platform: string;
    };
  }
}

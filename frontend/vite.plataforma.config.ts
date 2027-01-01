import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// La zona de superadministración (D7, ADR-031). Un build aparte, después del de la app y en la misma
// carpeta: así ningún fichero de los clientes la nombra ni comparte trozos con ella, y el service
// worker, que se genera en el primero, no la guarda.
export default defineConfig({
  plugins: [vue()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  publicDir: false,
  build: {
    outDir: "../backend/src/kapataz/static",
    emptyOutDir: false,
    assetsDir: "assets/plataforma",
    rollupOptions: { input: fileURLToPath(new URL("./plataforma.html", import.meta.url)) },
  },
});

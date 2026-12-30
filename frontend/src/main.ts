import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "@/app/App.vue";
import { createAppRouter } from "@/app/router";
import { listenForInstall } from "@/features/pwa/install";
import { startUpdates } from "@/features/pwa/updates";
import { createAppI18n } from "@/i18n";
import "@/styles/main.css";

listenForInstall();
// En desarrollo no hay service worker: lo genera el build.
if (import.meta.env.PROD) void startUpdates();

createApp(App).use(createPinia()).use(createAppRouter()).use(createAppI18n()).mount("#app");

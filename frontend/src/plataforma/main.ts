import { createApp } from "vue";
import "@/styles/main.css";
import { createZoneI18n } from "./i18n";
import PlatformApp from "./PlatformApp.vue";
import { createZoneRouter } from "./router";

createApp(PlatformApp).use(createZoneRouter()).use(createZoneI18n()).mount("#app");

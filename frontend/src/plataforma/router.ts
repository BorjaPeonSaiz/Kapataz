import {
  createRouter,
  createWebHistory,
  type RouteRecordRaw,
  type RouterHistory,
} from "vue-router";
import { getSession } from "./api";
import { admin } from "./session";
import AccountsView from "./views/AccountsView.vue";
import AiView from "./views/AiView.vue";
import ChangesView from "./views/ChangesView.vue";
import DeadlinesView from "./views/DeadlinesView.vue";
import EntryView from "./views/EntryView.vue";
import OverviewView from "./views/OverviewView.vue";
import RegistrationView from "./views/RegistrationView.vue";
import SupportView from "./views/SupportView.vue";

/** Las secciones, en el orden del menú. */
export const SECTIONS = [
  { path: "/", name: "overview", component: OverviewView },
  { path: "/cuentas", name: "accounts", component: AccountsView },
  { path: "/ia", name: "ai", component: AiView },
  { path: "/plazos", name: "deadlines", component: DeadlinesView },
  { path: "/registro", name: "registration", component: RegistrationView },
  { path: "/soporte", name: "support", component: SupportView },
  { path: "/cambios", name: "changes", component: ChangesView },
] as const;

const routes: RouteRecordRaw[] = [
  ...SECTIONS,
  { path: "/acceso", name: "entry", component: EntryView },
  { path: "/:rest(.*)*", redirect: { name: "overview" } },
];

export function createZoneRouter(history: RouterHistory = createWebHistory("/plataforma/")) {
  const router = createRouter({ history, routes });
  router.beforeEach(async (to) => {
    if (!admin.value) {
      const r = await getSession();
      if (r.ok) admin.value = r.data;
    }
    // Al acceso van igual quien no ha entrado y quien no es nadie: la página no los distingue.
    if (!admin.value) return to.name === "entry" ? true : { name: "entry" };
    return to.name === "entry" ? { name: "overview" } : true;
  });
  return router;
}

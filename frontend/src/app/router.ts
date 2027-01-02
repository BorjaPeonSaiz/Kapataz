import { createRouter, createWebHistory, type RouterHistory } from "vue-router";
import { useSessionStore } from "@/stores/session";

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  const router = createRouter({
    history,
    routes: [
      {
        path: "/",
        name: "chat",
        component: () => import("@/features/chat/ChatView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/conversaciones",
        name: "conversations",
        component: () => import("@/features/conversations/ConversationListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/documentos",
        name: "documents",
        component: () => import("@/features/documents/DocumentListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/documentos/:id",
        name: "document-review",
        component: () => import("@/features/documents/DocumentReviewView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos",
        name: "quotes",
        component: () => import("@/features/quotes/QuoteListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos/nuevo",
        name: "quote-new",
        component: () => import("@/features/quotes/QuoteCreateView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos/:id",
        name: "quote",
        component: () => import("@/features/quotes/QuoteView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos/:id/pdf",
        name: "quote-pdf",
        component: () => import("@/features/quotes/QuotePdfView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos/:id/facturar",
        name: "quote-billing",
        component: () => import("@/features/invoices/QuoteBillingView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/presupuestos/:id/versiones/:n",
        name: "quote-version",
        component: () => import("@/features/quotes/QuoteVersionView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/facturas",
        name: "invoices",
        component: () => import("@/features/invoices/InvoiceListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/facturas/nueva",
        name: "invoice-new",
        component: () => import("@/features/invoices/InvoiceCreateView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/facturas/:id",
        name: "invoice",
        component: () => import("@/features/invoices/InvoiceView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/facturas/:id/corregir",
        name: "invoice-correct",
        component: () => import("@/features/invoices/CorrectionView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/facturas/:id/pdf",
        name: "invoice-pdf",
        component: () => import("@/features/invoices/InvoicePdfView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/compras",
        name: "purchases",
        component: () => import("@/features/purchases/PurchaseListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/compras/proveedores",
        name: "suppliers",
        component: () => import("@/features/purchases/SupplierListView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/compras/proveedores/:id",
        name: "supplier",
        component: () => import("@/features/purchases/SupplierView.vue"),
        props: true,
        meta: { requiresAuth: true },
      },
      {
        path: "/mis-datos",
        name: "profile",
        component: () => import("@/features/profile/ProfileView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/ajustes",
        name: "settings",
        component: () => import("@/features/settings/SettingsView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/ajustes/seguridad",
        name: "security",
        component: () => import("@/features/settings/SecurityView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/catalogo",
        name: "catalog",
        component: () => import("@/features/catalog/CatalogView.vue"),
        meta: { requiresAuth: true },
      },
      {
        path: "/",
        component: () => import("@/features/account/AccessLayout.vue"),
        children: [
          {
            path: "acceso",
            name: "login",
            component: () => import("@/features/account/LoginView.vue"),
          },
          {
            path: "registro",
            name: "register",
            component: () => import("@/features/account/RegisterView.vue"),
          },
          {
            path: "verificar-email",
            name: "verify-email",
            component: () => import("@/features/account/VerifyEmailView.vue"),
          },
          {
            path: "recuperar",
            name: "recover",
            component: () => import("@/features/account/RecoverView.vue"),
          },
          {
            path: "restablecer",
            name: "reset-password",
            component: () => import("@/features/account/ResetPasswordView.vue"),
          },
        ],
      },
      {
        // Vacía: de paso al activar una versión nueva (AppNotices.vue). Abierta a mano, al chat.
        path: "/actualizando",
        name: "updating",
        component: { render: () => null },
        beforeEnter: (_to, from) => from.matched.length > 0 || { name: "chat" },
      },
      { path: "/:pathMatch(.*)*", redirect: { name: "chat" } },
    ],
  });

  // Sin sesión (GET /api/auth/me devuelve 401) → pantalla de acceso.
  router.beforeEach(async (to) => {
    const session = useSessionStore();
    if (!session.loaded || session.unreachable) await session.fetchMe();
    // Sin poder preguntarlo no se echa a nadie: App.vue enseña «Sin conexión» en su lugar (RF-MO-03).
    if (to.meta.requiresAuth && !session.user) return session.unreachable || { name: "login" };
    // «Atrás» mientras se cierra no abre otra pantalla de la cuenta (S10-23).
    if (session.closing && to.name !== "login") return false;
    if (to.name === "login" && session.user && session.leaving) {
      // Cerrar sesión: aquí la pantalla que se deja ya ha guardado o ha preguntado, y sigue
      // montada. Si el servidor no lo confirma, el acceso lo dice.
      await session.logout();
      return true;
    }
    if ((to.name === "login" || to.name === "register") && session.user) return { name: "chat" };
    return true;
  });

  return router;
}

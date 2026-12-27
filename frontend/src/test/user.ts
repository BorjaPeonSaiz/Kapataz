import type { components } from "@/api/schema";

type User = components["schemas"]["MeResponse"];

/** Un usuario con sesión en su cuenta, sin datos de ejemplo y sin poder emitir. */
export function testUser(changes: Partial<User> = {}): User {
  return {
    user_id: "u1",
    email: "a@b.c",
    tenant_id: "t1",
    space: "own",
    demo_available: false,
    can_issue: false,
    ai_notice: {
      version: "2026-12-27",
      pending: false,
      accepted_version: "2026-12-27",
      accepted_at: "2026-12-27T10:00:00Z",
    },
    ...changes,
  };
}

/** Quien todavía no ha aceptado el aviso de IA. */
export const PENDING_NOTICE: User["ai_notice"] = {
  version: "2026-12-27",
  pending: true,
  accepted_version: null,
  accepted_at: null,
};

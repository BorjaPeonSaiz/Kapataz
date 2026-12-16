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
    ...changes,
  };
}

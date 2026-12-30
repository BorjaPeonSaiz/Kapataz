<script setup lang="ts">
// Sesiones abiertas (RF-AC-02, docs/11 §5.5). Cerrar otra no pide confirmación: solo obliga a
// entrar otra vez.
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import BaseButton from "@/components/base/BaseButton.vue";
import FormError from "@/features/account/FormError.vue";
import { useSessionLost } from "@/features/account/useSessionLost";
import { formatAgo } from "@/lib/format";
import { closeOtherSessions, closeSession, getOpenSessions, type OpenSession } from "./securityApi";

const { t } = useI18n();
const sessionLost = useSessionLost();

const sessions = ref<OpenSession[] | null>(null);
const failed = ref(false);
/** El id de la que se está cerrando, o «others». */
const closing = ref<string | null>(null);
const error = ref("");
const done = ref("");
const title = ref<HTMLElement>();
const others = computed(() => (sessions.value ?? []).filter((s) => !s.current).length);

async function load() {
  failed.value = false;
  const r = await getOpenSessions();
  if (r.ok) sessions.value = r.data.items;
  else if (r.type === PROBLEM.notAuthenticated) sessionLost();
  else failed.value = true;
}
onMounted(load);

function name({ browser, system }: OpenSession): string {
  if (browser && system) return t("settings.security.sessions.device", { browser, system });
  return browser ?? system ?? t("settings.security.sessions.unknown");
}

async function close(what: string, run: () => Promise<ApiResult<null>>, message: string) {
  if (closing.value) return;
  closing.value = what;
  error.value = done.value = "";
  const r = await run();
  // Ya estaba cerrada: es lo que se quería.
  if (r.ok || r.type === PROBLEM.sessionNotFound) {
    await load();
    done.value = message;
    // El botón que se pulsó ya no está.
    title.value?.focus();
  } else if (r.type === PROBLEM.notAuthenticated) sessionLost();
  else error.value = t(r.offline ? "errors.network" : problemMessageKey(r));
  closing.value = null;
}
</script>

<template>
  <section class="flex flex-col gap-4" aria-labelledby="security-sessions">
    <h2
      id="security-sessions"
      ref="title"
      tabindex="-1"
      class="font-display text-xl text-text outline-none"
    >
      {{ t("settings.security.sessions.title") }}
    </h2>
    <p role="status" class="text-sm text-success empty:hidden">{{ done }}</p>
    <FormError :message="error" />
    <template v-if="failed">
      <p role="alert" class="text-text">{{ t("settings.security.sessions.loadError") }}</p>
      <BaseButton class="self-start" variant="secondary" @click="load">
        {{ t("settings.usage.retry") }}
      </BaseButton>
    </template>
    <template v-else-if="sessions">
      <ul class="flex flex-col divide-y divide-border rounded-md border border-border bg-surface">
        <li
          v-for="session in sessions"
          :key="session.id"
          class="flex items-center justify-between gap-3 p-4"
        >
          <span class="flex min-w-0 flex-col">
            <span class="font-semibold text-text">{{ name(session) }}</span>
            <span class="text-sm text-muted">
              {{
                session.current
                  ? t("settings.security.sessions.current")
                  : t("settings.security.sessions.active", { ago: formatAgo(session.last_seen_at) })
              }}
            </span>
          </span>
          <BaseButton
            v-if="!session.current"
            write
            variant="secondary"
            :loading="closing === session.id"
            :aria-label="
              t('settings.security.sessions.closeOne', {
                device: name(session),
                ago: formatAgo(session.last_seen_at),
              })
            "
            @click="
              close(
                session.id,
                () => closeSession(session.id),
                t('settings.security.sessions.closed'),
              )
            "
          >
            {{ t("settings.security.sessions.close") }}
          </BaseButton>
        </li>
      </ul>
      <BaseButton
        v-if="others > 1"
        write
        class="self-start"
        variant="secondary"
        :loading="closing === 'others'"
        @click="close('others', closeOtherSessions, t('settings.security.sessions.closedOthers'))"
      >
        {{ t("settings.security.sessions.closeOthers") }}
      </BaseButton>
    </template>
    <p v-else role="status" class="text-muted">{{ t("settings.security.loading") }}</p>
  </section>
</template>

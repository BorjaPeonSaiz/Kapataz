<script setup lang="ts">
// Los correos que pueden registrarse con el registro cerrado (RF-SA-07).
import { computed, nextTick, ref } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LoadState from "@/components/base/LoadState.vue";
import { allowEmail, disallowEmail, getAllowedEmails, type AllowedEmail } from "../api";
import { useLoaded } from "../useLoaded";
import ChangeSheet from "./ChangeSheet.vue";

const emit = defineEmits<{ done: [text: string] }>();
const { t } = useI18n();
const { data, state, load } = useLoaded(getAllowedEmails);

const typed = ref("");
const error = ref("");
const heading = ref<HTMLElement | null>(null);
/** Lo que se va a cambiar: habilitar un correo escrito o quitar uno de la lista. */
const change = ref<{ email: string; remove?: AllowedEmail } | null>(null);

function ask() {
  const email = typed.value.trim();
  error.value = email.includes("@") ? "" : t("problem.invalidEmail");
  if (!error.value) change.value = { email };
}

const sheet = computed(() => {
  if (!change.value) return null;
  const { email, remove } = change.value;
  const can = t("registration.can");
  const cannot = t("registration.cannot");
  return {
    title: t(remove ? "registration.removeTitle" : "registration.addTitle", { email }),
    before: remove ? can : cannot,
    after: remove ? cannot : can,
    run: () => (remove ? disallowEmail(remove.id) : allowEmail(email)),
  };
});

async function done() {
  const { email, remove } = change.value!;
  change.value = null;
  if (!remove) typed.value = "";
  emit("done", t(remove ? "registration.removed" : "registration.added", { email }));
  await load();
  await nextTick();
  if (remove) heading.value?.focus();
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <h2 ref="heading" tabindex="-1" class="font-display text-xl text-text outline-none">
      {{ t("registration.emails") }}
    </h2>
    <p class="text-sm text-muted">{{ t("registration.emailsHint") }}</p>
    <LoadState
      v-if="!data"
      :state="state"
      :loading="t('load.loading')"
      :error="t('load.error')"
      @retry="load"
    />
    <p v-else-if="!data.items.length" class="text-text">{{ t("registration.noEmails") }}</p>
    <ul v-else class="divide-y divide-border">
      <li
        v-for="e in data.items"
        :key="e.id"
        class="flex flex-wrap items-center justify-between gap-2 py-1"
      >
        <span class="min-w-0 break-all">{{ e.email }}</span>
        <BaseButton
          write
          variant="ghost"
          :aria-label="t('registration.removeLabel', { email: e.email })"
          @click="change = { email: e.email, remove: e }"
        >
          {{ t("registration.remove") }}
        </BaseButton>
      </li>
    </ul>
    <form class="flex flex-wrap items-start gap-3" novalidate @submit.prevent="ask">
      <BaseField
        v-model="typed"
        class="min-w-0 flex-1 basis-64"
        :label="t('registration.email')"
        :error="error"
        type="email"
        inputmode="email"
        autocomplete="off"
      />
      <BaseButton write type="submit" variant="secondary" class="sm:mt-6">
        {{ t("registration.add") }}
      </BaseButton>
    </form>
    <ChangeSheet
      v-if="sheet"
      v-bind="sheet"
      :affects="t('affects.none')"
      @done="done"
      @cancel="change = null"
    />
  </section>
</template>

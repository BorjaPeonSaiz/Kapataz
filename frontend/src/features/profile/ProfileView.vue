<script setup lang="ts">
// «Mis datos» (docs/08 §4, D2, CA-FA-02 a 04). Se guarda con botón: son datos que salen en
// documentos fiscales y un guardado a medias se imprime. Solo el nombre es obligatorio; lo que
// hace falta para emitir se exige al emitir (RN-F-06). El NIF y la serie se bloquean según diga
// el servidor, y el aviso de la serie que choca con el histórico propone otra.
//
// Con `?campo=` se llega desde «Completar» de una factura o de un presupuesto: el foco va a ese
// campo y, con `?volver=`, al guardar se vuelve allí.
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import { PROBLEM, problemMessageKey } from "@/api/problem";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useQuotesStore } from "@/stores/quotes";
import { getProfessional, saveProfessional, type Professional } from "./api";

type Field =
  | "name"
  | "taxId"
  | "address"
  | "tradeName"
  | "phone"
  | "email"
  | "iban"
  | "paymentDays"
  | "series";

const SERIES = /^[A-Z][A-Z0-9]{0,9}$/;
// Del código de lo que falta para emitir al campo de esta pantalla.
const FROM_MISSING: Record<string, Field> = {
  issuer_name: "name",
  issuer_tax_id: "taxId",
  issuer_address: "address",
  name: "name",
  taxId: "taxId",
  address: "address",
  series: "series",
};

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const quotes = useQuotesStore();

const state = ref<"loading" | "ready" | "error">("loading");
const data = ref<Professional | null>(null);
const form = reactive<Record<Field, string>>({
  name: "",
  taxId: "",
  address: "",
  tradeName: "",
  phone: "",
  email: "",
  iban: "",
  paymentDays: "30",
  series: "F",
});
let baseline = "";
const attempted = ref(false);
const saving = ref(false);
const failure = ref("");
const serverErrors = reactive<Partial<Record<Field, string>>>({});
const conflict = ref(false);
const done = ref("");
const leaveSheet = ref(false);
let leaveResolve: ((leave: boolean) => void) | null = null;
const root = ref<HTMLElement | null>(null);

const readOnly = computed(() => quotes.readOnly);
const dirty = computed(() => JSON.stringify(form) !== baseline);
const year = computed(() => data.value?.next_number.split("-")[1] ?? "");
const back = computed(() => {
  const v = route.query.volver;
  // Solo rutas de la propia app: nunca otro origen.
  return typeof v === "string" && v.startsWith("/") && !v.startsWith("//") ? v : null;
});

const clientErrors = computed<Partial<Record<Field, string>>>(() => {
  const errors: Partial<Record<Field, string>> = {};
  if (!form.name.trim()) errors.name = t("profile.nameError");
  const days = form.paymentDays.trim();
  if (!/^\d+$/.test(days) || Number(days) > 365) errors.paymentDays = t("profile.paymentDaysError");
  if (!SERIES.test(form.series.trim())) errors.series = t("profile.seriesError");
  return errors;
});
const errorOf = (field: Field) =>
  serverErrors[field] || (attempted.value ? clientErrors.value[field] : "") || "";

function fill(p: Professional) {
  data.value = p;
  form.name = p.name ?? "";
  form.taxId = p.tax_id ?? "";
  form.address = p.address ?? "";
  form.tradeName = p.trade_name ?? "";
  form.phone = p.phone ?? "";
  form.email = p.email ?? "";
  form.iban = p.iban ?? "";
  form.paymentDays = String(p.payment_days);
  form.series = p.invoice_series;
  baseline = JSON.stringify(form);
}

async function load() {
  state.value = "loading";
  const r = quotes.observe(await getProfessional());
  if (!r.ok) {
    state.value = "error";
    return;
  }
  fill(r.data);
  state.value = "ready";
}

const orNull = (text: string) => (text.trim() ? text.trim() : null);

function clearServerErrors() {
  for (const key of Object.keys(serverErrors) as Field[]) delete serverErrors[key];
}

async function focusField(field: Field) {
  await nextTick();
  root.value?.querySelector<HTMLElement>(`[data-field="${field}"] input`)?.focus();
}

async function save() {
  const current = data.value;
  if (!current || saving.value || readOnly.value) return;
  attempted.value = true;
  done.value = "";
  failure.value = "";
  clearServerErrors();
  const first = (Object.keys(clientErrors.value) as Field[])[0];
  if (first) {
    await focusField(first);
    return;
  }
  saving.value = true;
  const r = quotes.observe(
    await saveProfessional({
      name: form.name.trim(),
      trade_name: orNull(form.tradeName),
      tax_id: orNull(form.taxId),
      address: orNull(form.address),
      phone: orNull(form.phone),
      email: orNull(form.email),
      iban: orNull(form.iban),
      payment_days: Number(form.paymentDays.trim()),
      invoice_series: form.series.trim(),
      lock_version: current.lock_version,
    }),
  );
  saving.value = false;
  if (r.ok) {
    fill(r.data);
    attempted.value = false;
    done.value = t("profile.saved");
    if (back.value) await router.push(back.value);
    return;
  }
  const field = fieldOf(r.type);
  if (r.type === PROBLEM.dataModified) conflict.value = true;
  else if (field) {
    serverErrors[field] = t(problemMessageKey(r));
    await focusField(field);
  } else failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
}

function fieldOf(type: string | undefined): Field | null {
  switch (type) {
    case PROBLEM.taxIdInvalid:
    case PROBLEM.taxIdLocked:
      return "taxId";
    case PROBLEM.phoneInvalid:
      return "phone";
    case PROBLEM.ibanInvalid:
      return "iban";
    case PROBLEM.seriesInvalid:
    case PROBLEM.seriesUnavailable:
      return "series";
    default:
      return null;
  }
}

/** «Cargar lo último»: lee lo guardado en otro sitio; lo escrito aquí queda a la vista. */
const mine = ref<{ label: string; value: string }[]>([]);
async function reload() {
  const labels: Record<Field, string> = {
    name: t("profile.name"),
    taxId: t("profile.taxId"),
    address: t("profile.address"),
    tradeName: t("profile.tradeName"),
    phone: t("profile.phone"),
    email: t("profile.email"),
    iban: t("profile.iban"),
    paymentDays: t("profile.paymentDays"),
    series: t("profile.series"),
  };
  const before = JSON.parse(baseline) as Record<Field, string>;
  const written = (Object.keys(form) as Field[])
    .filter((f) => form[f] !== before[f])
    .map((f) => ({ label: labels[f], value: form[f] || "—" }));
  const r = quotes.observe(await getProfessional());
  if (!r.ok) {
    failure.value = r.offline ? t("errors.network") : t(problemMessageKey(r));
    return;
  }
  fill(r.data);
  mine.value = written;
  conflict.value = false;
}

function useProposal() {
  const proposed = data.value?.series_clash?.proposed_series;
  if (proposed) form.series = proposed;
  void focusField("series");
}

function askLeave(): Promise<boolean> {
  leaveSheet.value = true;
  return new Promise((resolve) => {
    leaveResolve = resolve;
  });
}
function answerLeave(leave: boolean) {
  leaveSheet.value = false;
  leaveResolve?.(leave);
  leaveResolve = null;
}
onBeforeRouteLeave(() => !dirty.value || readOnly.value || askLeave());

onMounted(async () => {
  await load();
  const campo = route.query.campo;
  const field = typeof campo === "string" ? FROM_MISSING[campo] : undefined;
  if (field) await focusField(field);
});
</script>

<template>
  <main id="contenido" ref="root" class="mx-auto flex max-w-xl flex-col gap-4 p-4 pb-28 lg:pb-6">
    <header class="flex flex-col gap-1">
      <h1 class="font-display text-2xl text-text">{{ t("profile.title") }}</h1>
      <p class="text-text">{{ t("profile.intro") }}</p>
    </header>

    <div v-if="state === 'loading'" aria-busy="true" class="flex flex-col gap-3">
      <div
        v-for="n in 4"
        :key="n"
        class="h-16 animate-pulse rounded-md bg-surface-alt motion-reduce:animate-none"
      />
      <p class="sr-only" role="status">{{ t("profile.loading") }}</p>
    </div>
    <BaseAlert v-else-if="state === 'error' || !data" tone="danger" :title="t('profile.loadError')">
      <template #actions>
        <BaseButton variant="secondary" @click="load">{{ t("profile.retry") }}</BaseButton>
      </template>
    </BaseAlert>

    <form v-else class="flex flex-col gap-6" novalidate @submit.prevent="save">
      <BaseAlert v-if="readOnly" tone="info" quiet :title="t('profile.readOnly')" />
      <BaseAlert v-if="conflict" tone="danger" :title="t('profile.conflict.title')">
        {{ t("profile.conflict.body") }}
        <template #actions>
          <BaseButton @click="reload">{{ t("profile.conflict.reload") }}</BaseButton>
        </template>
      </BaseAlert>
      <section v-if="mine.length" class="rounded-md border border-border-strong bg-surface p-3">
        <h2 class="font-sans text-base font-semibold text-text">
          {{ t("profile.conflict.mine") }}
        </h2>
        <ul class="mt-2 flex list-disc flex-col gap-1 pl-5 text-text">
          <li v-for="item in mine" :key="item.label" class="break-words">
            {{ item.label }}: {{ item.value }}
          </li>
        </ul>
      </section>
      <BaseAlert v-if="failure" tone="danger" :title="failure" />

      <fieldset class="flex flex-col gap-4">
        <legend class="mb-2 font-display text-xl text-text">
          {{ t("profile.sections.fiscal") }}
        </legend>
        <BaseField
          v-model="form.name"
          data-field="name"
          :label="`${t('profile.name')} (${t('profile.required')})`"
          autocomplete="name"
          :maxlength="120"
          :readonly="readOnly"
          :error="errorOf('name')"
          required
        />
        <BaseField
          v-model="form.taxId"
          data-field="taxId"
          :label="`${t('profile.taxId')} (${t('profile.neededToIssue')})`"
          autocomplete="off"
          :maxlength="20"
          :readonly="readOnly || data.tax_id_locked"
          :hint="data.tax_id_locked ? t('profile.taxIdLocked') : undefined"
          :error="errorOf('taxId')"
        />
        <BaseField
          v-model="form.address"
          data-field="address"
          :label="`${t('profile.address')} (${t('profile.neededToIssue')})`"
          autocomplete="street-address"
          :maxlength="250"
          :readonly="readOnly"
          :error="errorOf('address')"
        />
      </fieldset>

      <fieldset class="flex flex-col gap-4">
        <legend class="mb-2 font-display text-xl text-text">
          {{ t("profile.sections.contact") }}
        </legend>
        <BaseField
          v-model="form.tradeName"
          data-field="tradeName"
          :label="`${t('profile.tradeName')} (${t('common.optional')})`"
          autocomplete="organization"
          :maxlength="120"
          :readonly="readOnly"
        />
        <BaseField
          v-model="form.phone"
          data-field="phone"
          type="tel"
          inputmode="tel"
          :label="`${t('profile.phone')} (${t('common.optional')})`"
          autocomplete="tel"
          :maxlength="30"
          :readonly="readOnly"
          :error="errorOf('phone')"
        />
        <BaseField
          v-model="form.email"
          data-field="email"
          type="email"
          inputmode="email"
          :label="`${t('profile.email')} (${t('common.optional')})`"
          autocomplete="email"
          :maxlength="254"
          :readonly="readOnly"
        />
      </fieldset>

      <fieldset class="flex flex-col gap-4">
        <legend class="mb-2 font-display text-xl text-text">
          {{ t("profile.sections.payments") }}
        </legend>
        <BaseField
          v-model="form.iban"
          data-field="iban"
          :label="`${t('profile.iban')} (${t('common.optional')})`"
          autocomplete="off"
          :maxlength="68"
          :hint="t('profile.ibanHelp')"
          :readonly="readOnly"
          :error="errorOf('iban')"
        />
        <BaseField
          v-model="form.paymentDays"
          data-field="paymentDays"
          inputmode="numeric"
          :label="t('profile.paymentDays')"
          autocomplete="off"
          :hint="t('profile.paymentDaysHelp')"
          :readonly="readOnly"
          :error="errorOf('paymentDays')"
        />
      </fieldset>

      <fieldset class="flex flex-col gap-4">
        <legend class="mb-2 font-display text-xl text-text">
          {{ t("profile.sections.numbering") }}
        </legend>
        <BaseField
          v-model="form.series"
          data-field="series"
          :label="t('profile.series')"
          autocomplete="off"
          :maxlength="20"
          :readonly="readOnly || (data.series_locked && !data.series_clash)"
          :hint="
            data.series_locked && !data.series_clash
              ? t('profile.seriesLocked', { year })
              : t('profile.seriesHelp')
          "
          :error="errorOf('series')"
          @focusout="form.series = form.series.toUpperCase()"
        />
        <p class="text-sm text-text" data-testid="next-number">
          {{ t("profile.next", { number: data.next_number }) }}
        </p>
        <BaseAlert
          v-if="data.series_clash"
          tone="warning"
          :title="
            t(data.series_locked ? 'profile.seriesClashLocked' : 'profile.seriesClash', {
              series: data.invoice_series,
              year,
              example: data.series_clash.example,
            })
          "
        >
          <template v-if="data.series_clash.proposed_series && !readOnly" #actions>
            <BaseButton variant="secondary" @click="useProposal">
              {{ t("profile.useProposal", { series: data.series_clash.proposed_series }) }}
            </BaseButton>
          </template>
        </BaseAlert>
      </fieldset>

      <div v-if="!readOnly" class="flex flex-col gap-2">
        <p class="text-sm" :class="dirty ? 'text-warning' : 'text-muted'" role="status">
          {{ dirty ? t("profile.unsaved") : done }}
        </p>
        <BaseButton type="submit" size="lg" block :loading="saving">
          {{ saving ? t("profile.saving") : t("profile.save") }}
        </BaseButton>
      </div>
    </form>

    <ConfirmSheet
      v-if="leaveSheet"
      :title="t('profile.leave.title')"
      :body="t('profile.leave.body')"
      :confirm-label="t('profile.leave.leave')"
      :cancel-label="t('profile.leave.stay')"
      @confirm="answerLeave(true)"
      @cancel="answerLeave(false)"
    />
  </main>
</template>

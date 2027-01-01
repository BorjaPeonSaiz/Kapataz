<script setup lang="ts">
// La hoja «Antes / Después» por la que pasa todo cambio (docs/11 §12). Dice a quién afecta y, en los
// delicados, pide otra vez el código (K22). Si solo el servidor sabe que hace falta, lo pide entonces.
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "@/api/result";
import BaseAlert from "@/components/base/BaseAlert.vue";
import BaseField from "@/components/base/BaseField.vue";
import ConfirmSheet from "@/components/base/ConfirmSheet.vue";
import { useHold } from "@/features/account/useHold";
import { problemKey, ZONE_PROBLEM } from "../problem";

const props = defineProps<{
  title: string;
  before: string;
  after: string;
  affects: string;
  note?: string;
  /** Pide el código. */
  code?: boolean;
  /** Por qué aún no se puede confirmar. */
  blocked?: string;
  run: (code?: string) => Promise<ApiResult<unknown>>;
}>();
const emit = defineEmits<{ done: []; cancel: [] }>();

const { t } = useI18n();
const { held, hold } = useHold();
const asksCode = ref(props.code);
const codeTyped = ref("");
const codeError = ref("");
const failure = ref("");
const busy = ref(false);

async function confirm() {
  const typed = codeTyped.value.replace(/\s/g, "");
  codeError.value = asksCode.value && !/^\d{6}$/.test(typed) ? t("sheet.codeMissing") : "";
  if (codeError.value || busy.value) return;
  busy.value = true;
  failure.value = "";
  const r = await props.run(asksCode.value ? typed : undefined);
  busy.value = false;
  if (r.ok) return emit("done");
  codeTyped.value = "";
  if (r.type === ZONE_PROBLEM.wrongCode) {
    codeError.value = t(asksCode.value ? problemKey(r) : "sheet.codeNeeded");
    asksCode.value = true;
  } else if (r.type === PROBLEM.tooManyAttempts) {
    const seconds = r.retryAfter ?? 60;
    const minutes = Math.ceil(seconds / 60);
    hold(seconds);
    failure.value = t(problemKey(r), { count: minutes }, minutes);
  } else failure.value = t(problemKey(r));
}
</script>

<template>
  <ConfirmSheet
    write
    :title="title"
    :confirm-label="t('sheet.confirm')"
    :cancel-label="t('sheet.cancel')"
    :loading="busy"
    :confirm-disabled="!!blocked || held"
    :disabled-reason="blocked"
    @confirm="confirm"
    @cancel="emit('cancel')"
  >
    <div class="flex flex-col gap-4">
      <dl class="flex flex-col gap-2">
        <div>
          <dt class="text-sm text-muted">{{ t("sheet.before") }}</dt>
          <dd class="num break-words text-text" data-testid="before">{{ before }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">{{ t("sheet.after") }}</dt>
          <dd class="num break-words font-semibold text-text" data-testid="after">{{ after }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">{{ t("sheet.affects") }}</dt>
          <dd class="text-text">{{ affects }}</dd>
        </div>
      </dl>
      <p v-if="note" class="text-sm text-text">{{ note }}</p>
      <slot />
      <BaseField
        v-if="asksCode"
        v-model="codeTyped"
        :label="t('sheet.code')"
        :hint="t('sheet.codeHint')"
        :error="codeError"
        :maxlength="10"
        autocomplete="one-time-code"
        inputmode="numeric"
        required
      />
      <BaseAlert v-if="failure" tone="danger" :title="failure" />
    </div>
  </ConfirmSheet>
</template>

<script setup lang="ts">
// Cuentas: email, tipo, alta, IA y coste del mes (RF-SA-03 y RF-SA-05). Nunca nombres ni facturas.
import { nextTick, onMounted, ref, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";
import LoadState from "@/components/base/LoadState.vue";
import { formatDate, formatDollars } from "@/lib/format";
import { getAccounts, type Account } from "../api";
import AccountPanel from "../components/AccountPanel.vue";
import CourtesyForm from "../components/CourtesyForm.vue";
import PageFooter from "../components/PageFooter.vue";
import ZoneScreen from "../components/ZoneScreen.vue";
import { formatTokens } from "../format";
import { useSettings } from "../useLoaded";
import { usePages } from "../usePages";

const { t } = useI18n();
const { data, state, load: loadSettings } = useSettings();

const typed = ref("");
const search = ref("");
const pages = usePages<Account>((cursor) => getAccounts(search.value, cursor));
const { items, next, state: listState, loadingMore, moreFailed } = pages;
onMounted(pages.load);
function find() {
  search.value = typed.value.trim();
  selected.value = null;
  void pages.load();
}

const done = ref("");
const selected = shallowRef<Account | null>(null);
/** Sube al abrir una ficha: pulsar «Ver» en la que ya está abierta lleva otra vez a ella. */
const opened = ref(0);
function openPanel(account: Account) {
  selected.value = account;
  opened.value++;
}
const openerId = (account: Account) => `ver-${account.id}`;
async function closePanel() {
  const account = selected.value;
  selected.value = null;
  await nextTick();
  if (account) document.getElementById(openerId(account))?.focus();
}
async function changed(text: string) {
  const old = selected.value!;
  done.value = text;
  void closePanel();
  // Su porcentaje también cambia: lo da el servidor.
  const r = await getAccounts(old.email);
  const fresh = r.ok && r.data.items.find((a) => a.id === old.id);
  if (fresh) pages.replace(old, fresh);
  else void pages.load();
}
function showAll() {
  typed.value = "";
  find();
}
function created(text: string) {
  done.value = text;
  void pages.load();
}
</script>

<template>
  <ZoneScreen
    :title="t('accounts.title')"
    :ready="!!data"
    :state="state"
    :done="done"
    @retry="loadSettings"
  >
    <form role="search" class="flex flex-wrap items-end gap-3" novalidate @submit.prevent="find">
      <BaseField
        v-model="typed"
        class="min-w-0 flex-1 basis-64"
        :label="t('accounts.search')"
        type="search"
        autocomplete="off"
        :maxlength="254"
      />
      <BaseButton type="submit" variant="secondary">{{ t("accounts.apply") }}</BaseButton>
    </form>
    <AccountPanel
      v-if="selected && data"
      :key="opened"
      :account="selected"
      :platform-limit="data.settings.ai_account_token_limit"
      @changed="changed"
      @close="closePanel"
    />
    <LoadState
      v-if="!items"
      :state="listState"
      :loading="t('load.loading')"
      :error="t('load.error')"
      @retry="pages.load"
    />
    <div v-else-if="!items.length" class="flex flex-col items-start gap-3">
      <p class="break-words text-muted">
        {{ search ? t("accounts.emptySearch", { query: search }) : t("accounts.empty") }}
      </p>
      <BaseButton v-if="search" variant="secondary" @click="showAll">
        {{ t("accounts.showAll") }}
      </BaseButton>
    </div>
    <div
      v-else
      class="focus-ring relative overflow-x-auto"
      role="region"
      :aria-label="t('accounts.table')"
      tabindex="0"
    >
      <table class="w-full border-collapse text-left text-sm text-text">
        <thead>
          <tr class="border-b-2 border-border-strong">
            <th scope="col" class="py-2 pr-3">{{ t("accounts.email") }}</th>
            <th scope="col" class="py-2 pr-3">{{ t("accounts.kind") }}</th>
            <th scope="col" class="py-2 pr-3">{{ t("accounts.created") }}</th>
            <th scope="col" class="py-2 pr-3 text-right">{{ t("accounts.usage") }}</th>
            <th scope="col" class="py-2 pr-3 text-right">{{ t("accounts.cost") }}</th>
            <th scope="col" class="py-2 pr-3 text-right">{{ t("accounts.limit") }}</th>
            <th scope="col">
              <span class="sr-only">{{ t("accounts.open") }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in items" :key="a.id" class="border-b border-border">
            <th scope="row" class="min-w-40 break-all py-2 pr-3 font-medium">{{ a.email }}</th>
            <td class="py-2 pr-3">{{ t(`accounts.${a.kind}`) }}</td>
            <td class="num py-2 pr-3">{{ formatDate(a.created_at) }}</td>
            <td class="num py-2 pr-3 text-right">
              {{ t("accounts.usageValue", { percent: a.cost.percent_used }) }}
            </td>
            <td class="num py-2 pr-3 text-right">
              {{
                a.cost.models_without_price.length
                  ? t("accounts.atLeast", { cost: formatDollars(a.cost.dollars) })
                  : formatDollars(a.cost.dollars)
              }}
            </td>
            <td class="num py-2 pr-3 text-right">
              {{ formatTokens(a.limit_tokens) }}
              <span v-if="a.has_own_limit" class="text-muted">({{ t("accounts.ownLimit") }})</span>
            </td>
            <td class="py-1 text-right">
              <BaseButton
                :id="openerId(a)"
                variant="ghost"
                :aria-label="t('accounts.openLabel', { email: a.email })"
                @click="openPanel(a)"
              >
                {{ t("accounts.open") }}
              </BaseButton>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <PageFooter
      v-if="items"
      :more="!!next"
      :loading="loadingMore"
      :failed="moreFailed"
      @more="pages.more"
    />
    <CourtesyForm @created="created" />
  </ZoneScreen>
</template>

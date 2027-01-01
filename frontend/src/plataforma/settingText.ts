// Cómo se lee el valor de un ajuste, en las hojas y en «Cambios».
import { useI18n } from "vue-i18n";
import { formatTokens } from "./format";

export function useSettingText() {
  const { t, te } = useI18n();
  return (setting: string, value: string | null): string => {
    if (value === null || value === "") return t("setting.unset");
    if (setting === "registration_open") return t(value === "true" ? "value.open" : "value.closed");
    if (setting.endsWith("_token_limit")) return t("value.tokens", { value: formatTokens(value) });
    if (setting.endsWith("_days")) return t("value.days", { count: Number(value) }, Number(value));
    const effort = `value.effort.${value}`;
    return setting.startsWith("effort_") && te(effort) ? t(effort) : value;
  };
}

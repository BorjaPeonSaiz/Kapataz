<script setup lang="ts">
// El buscador de un listado, con «Borrar» mientras hay algo escrito.
import BaseButton from "@/components/base/BaseButton.vue";
import BaseField from "@/components/base/BaseField.vue";

defineProps<{ label: string; placeholder: string; clearLabel: string }>();
const search = defineModel<string>({ required: true });
const emit = defineEmits<{ apply: []; clear: [] }>();
</script>

<template>
  <BaseField
    v-model="search"
    type="search"
    :label="label"
    :placeholder="placeholder"
    autocomplete="off"
    @keydown.enter.prevent="emit('apply')"
  />
  <div v-if="search" class="-mt-2">
    <BaseButton variant="ghost" @click="emit('clear')">{{ clearLabel }}</BaseButton>
  </div>
</template>

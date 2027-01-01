<script setup lang="ts">
import SupportText from "@/components/base/SupportText.vue";
defineProps<{ message: string }>();
</script>

<template>
  <p v-if="message" role="alert" class="rounded-md bg-danger-bg p-3 text-sm text-danger">
    <SupportText :text="message" />
  </p>
</template>

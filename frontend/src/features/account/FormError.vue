<script setup lang="ts">
defineProps<{ message: string }>();
</script>

<template>
  <p v-if="message" role="alert" class="rounded-md bg-danger-bg p-3 text-sm text-danger">
    {{ message }}
  </p>
</template>

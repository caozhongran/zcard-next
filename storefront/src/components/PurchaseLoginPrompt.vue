<script setup lang="ts">
import { useRoute } from 'vue-router';
import { t as $t } from '@/i18n';

const route = useRoute();
</script>

<template>
  <div class="purchase-login" role="status">
    <p>{{ $t('登录后即可继续结算。') }}</p>
    <router-link class="btn btn-primary" :to="{ path: '/login', query: { redirect: route.fullPath } }">
      {{ $t('请先登录后购买') }}
    </router-link>
  </div>
</template>

<style scoped>
.purchase-login p { margin: 0 0 8px; }
</style>

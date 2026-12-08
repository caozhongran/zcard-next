<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import { contactRequiredLabel, contactValid, type TradeConfig } from '@/api';
import { t as $t } from '@/i18n';

const props = defineProps<{
  trade: TradeConfig;
  guest: boolean;
  physicalOnly: boolean;
  mixed?: boolean;
  compact?: boolean;
}>();
const password = defineModel<string>('password', { required: true });
const contact = defineModel<string>('contact', { required: true });
const passwordInput = ref<HTMLInputElement>();
const contactInput = ref<HTMLInputElement>();
const attempted = ref(false);
const points = ref(false);
const emailRequired = computed(() => props.physicalOnly && props.guest);
const passwordRequired = computed(() => !props.physicalOnly &&
  (props.trade.queryPasswordRequired || (props.guest && props.mixed) || points.value));
const showContact = computed(() => emailRequired.value || (!props.physicalOnly &&
  (props.guest || props.trade.contactScope === 'all') && (!props.compact || props.trade.contactRequired !== 'none')));
const contactRequired = computed(() => emailRequired.value ||
  (!points.value && showContact.value && props.trade.contactRequired !== 'none'));
const passwordError = computed(() => attempted.value && passwordRequired.value && password.value.trim().length < 4
  ? $t('请设置查询密码（至少 4 位，取货时使用）') : '');
const contactError = computed(() => {
  if (!attempted.value || !contactRequired.value) return '';
  const value = contact.value.trim();
  if (emailRequired.value) {
    if (!value) return $t('请填写邮箱');
    return contactValid(value, 'email') ? '' : $t('请填写有效邮箱，用于订单通知与找回');
  }
  const label = contactRequiredLabel(props.trade.contactRequired);
  if (!value) return $t('请填写联系方式（{0}），用于订单查询与售后', [label]);
  return contactValid(value, props.trade.contactRequired) ? '' : $t('联系方式格式不符（需要{0}）', [label]);
});

function validate(usePoints = false) {
  points.value = usePoints;
  attempted.value = true;
  if (!passwordError.value && !contactError.value) return true;
  void nextTick(() => (passwordError.value ? passwordInput.value : contactInput.value)?.focus());
  return false;
}

defineExpose({ validate });
</script>

<template>
  <div class="checkout-contact" :class="{ compact }">
    <div v-if="!physicalOnly" class="checkout-field">
      <label for="checkout-password">{{ $t('查询密码（取货用，至少 4 位）') }}<span v-if="passwordRequired"> *</span></label>
      <input id="checkout-password" ref="passwordInput" v-model="password" class="input" type="text"
        :placeholder="compact ? $t('查询密码') : $t('用于取货验证（忘记将无法取货）')"
        :aria-invalid="!!passwordError" :aria-describedby="passwordError ? 'checkout-password-error' : undefined" />
      <small v-if="passwordError" id="checkout-password-error" role="alert">{{ passwordError }}</small>
    </div>
    <div v-if="showContact" class="checkout-field">
      <label for="checkout-contact">{{ emailRequired ? $t('邮箱（订单通知与找回）') : $t('联系方式') }}{{ contactRequired ? ' *' : $t('（选填）') }}</label>
      <input id="checkout-contact" ref="contactInput" v-model="contact" class="input"
        :type="emailRequired ? 'email' : 'text'" :autocomplete="emailRequired ? 'email' : undefined"
        :placeholder="emailRequired ? $t('填写用于接收订单验证码的邮箱') : $t('用于订单查询与售后（{0}）', [contactRequiredLabel(trade.contactRequired)])"
        :aria-invalid="!!contactError" :aria-describedby="contactError ? 'checkout-contact-error' : undefined" />
      <small v-if="contactError" id="checkout-contact-error" role="alert">{{ contactError }}</small>
    </div>
  </div>
</template>

<style scoped>
.checkout-contact, .checkout-field { display: flex; flex-direction: column; gap: 6px; }
.checkout-contact { margin-bottom: 12px; gap: 12px; }
.checkout-contact.compact { flex-direction: row; flex-wrap: wrap; margin-bottom: 0; }
.checkout-field label { font-size: 13px; font-weight: 600; }
.checkout-field small { color: #b91c1c; }
.checkout-field input[aria-invalid="true"] { border-color: #b91c1c; }
</style>

<template>
  <Teleport to="body">
    <div v-if="visible" class="modal-overlay" @click.self="$emit('close')">
      <div class="modal-card" role="dialog" aria-modal="true" :aria-label="title" :style="{ width }">
        <div class="modal-header">
          <span>{{ title }}</span>
          <button class="modal-close" aria-label="关闭" @click="$emit('close')">✕</button>
        </div>
        <div class="modal-body">
          <slot />
        </div>
        <div v-if="$slots.footer" class="modal-footer">
          <slot name="footer" />
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
defineProps<{
  visible: boolean
  title: string
  width?: string
}>()

defineEmits<{
  (e: 'close'): void
}>()
</script>

<style scoped>
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.6);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}

.modal-card {
  width: 420px;
  max-width: 92vw;
  background: #1f2937;
  border-radius: 10px;
  border: 1px solid #374151;
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid #374151;
  font-size: 15px;
  font-weight: 600;
  color: #e5e7eb;
}

.modal-close {
  background: none;
  border: none;
  color: #9ca3af;
  font-size: 14px;
  cursor: pointer;
  padding: 2px 6px;
}

.modal-close:hover {
  color: #e5e7eb;
}

.modal-body {
  padding: 18px;
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 0 18px 18px;
}
@media (max-width:820px), (max-width:960px) and (max-height:500px) {
  .modal-overlay { padding:calc(10px + var(--safe-top)) calc(10px + var(--safe-right)) calc(10px + var(--safe-bottom)) calc(10px + var(--safe-left)); }
  .modal-card { max-width:100%; max-height:100%; display:flex; flex-direction:column; }
  .modal-header { padding:4px 6px 4px 14px; }
  .modal-close { min-width:44px; font-size:18px; }
  .modal-body { padding:12px; overflow:auto; overscroll-behavior:contain; }
  .modal-footer { flex-wrap:wrap; padding:6px 12px 12px; }
}
</style>

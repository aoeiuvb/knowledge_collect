import { computed } from 'vue'
import { usePreferredDark, useStorage } from '@vueuse/core'
import { darkTheme, type GlobalThemeOverrides } from 'naive-ui'

export type ThemeMode = 'auto' | 'light' | 'dark'

const mode = useStorage<ThemeMode>('kc-theme', 'auto')
const preferDark = usePreferredDark()

export const isDark = computed(() => (mode.value === 'auto' ? preferDark.value : mode.value === 'dark'))

const FONT =
  "'Inter', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei', 'Noto Sans CJK SC', system-ui, -apple-system, sans-serif"

const common = {
  fontFamily: FONT,
  borderRadius: '10px',
  borderRadiusSmall: '8px',
  fontSize: '14px',
}

const lightOverrides: GlobalThemeOverrides = {
  common: {
    ...common,
    primaryColor: '#5B5BD6',
    primaryColorHover: '#6E6EE0',
    primaryColorPressed: '#4A4AC4',
    primaryColorSuppl: '#6E6EE0',
    bodyColor: '#F5F6FA',
    cardColor: '#FFFFFF',
    modalColor: '#FFFFFF',
    popoverColor: '#FFFFFF',
    borderColor: '#E7E8EF',
    dividerColor: '#EEEFF4',
  },
  Card: { borderRadius: '10px' },
  DataTable: { thColor: '#FAFAFC', borderColor: '#EEEFF4' },
}

const darkOverrides: GlobalThemeOverrides = {
  common: {
    ...common,
    primaryColor: '#8B8BF5',
    primaryColorHover: '#A0A0F8',
    primaryColorPressed: '#7474E8',
    primaryColorSuppl: '#A0A0F8',
    bodyColor: '#0E1016',
    cardColor: '#161922',
    modalColor: '#1A1D27',
    popoverColor: '#1C1F2A',
    borderColor: '#262A36',
    dividerColor: '#232733',
  },
  Card: { borderRadius: '10px' },
  DataTable: { thColor: '#1A1D27', borderColor: '#232733', tdColor: '#161922' },
}

export function useTheme() {
  return {
    mode,
    isDark,
    theme: computed(() => (isDark.value ? darkTheme : null)),
    overrides: computed(() => (isDark.value ? darkOverrides : lightOverrides)),
    cycle() {
      mode.value = mode.value === 'auto' ? 'light' : mode.value === 'light' ? 'dark' : 'auto'
    },
  }
}

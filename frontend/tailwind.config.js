/**
 * Colours are combination 341 from Sanzo Wada's "A Dictionary of Color
 * Combinations" (Cossack Green, Light Glaucous Blue, Deep Slate Olive,
 * Grenadine Pink), plus Yellow Ocher from the same book for warnings.
 *
 * @type {import('tailwindcss').Config}
 */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ink: { DEFAULT: '#1E201E', soft: '#4A514E' },
        water: { DEFAULT: '#A3CADD', light: '#E4EFF5', dark: '#86B4CB' },
        moss: '#24521D',
        flare: { DEFAULT: '#E8623A', text: '#A2330F', light: '#FBE5DD' },
        ocher: { DEFAULT: '#DDB02F', text: '#6B4C00', light: '#F8EFD2' },
        rule: '#CFDCE2',
      },
      fontFamily: {
        sans: ['"Schibsted Grotesk Variable"', 'system-ui', 'sans-serif'],
        code: ['"Spline Sans Mono Variable"', 'ui-monospace', 'Consolas', 'monospace'],
      },
      fontSize: {
        small: ['0.8125rem', '1.25rem'],
        base: ['0.9375rem', '1.4375rem'],
        title: ['1.25rem', '1.625rem'],
        headline: ['1.875rem', '2.25rem'],
      },
      screens: {
        // Below `split` only one pane shows; below `wide` a step replaces the chart.
        split: '768px',
        wide: '1200px',
      },
    },
  },
  plugins: [],
};

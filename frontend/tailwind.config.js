/**
 * The colours of a printed sea chart, the same as on the website: land is buff, what dries at low tide is green,
 * shallow water is blue, deep water is white, and what nobody must miss is magenta. Values for day and night are in
 * `src/index.css`.
 *
 * @type {import('tailwindcss').Config}
 */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: Object.fromEntries(
        [
          'land', 'land-soft', 'tidal', 'shoal', 'shallow', 'mid', 'deep', 'ink', 'soft', 'line',
          'home', 'sunk', 'sunk-soft', 'on-sunk', 'amber', 'on-amber', 'warn',
        ].map((name) => [name, `var(--${name})`]),
      ),
      fontFamily: {
        sans: ['"Geologica Variable"', 'system-ui', 'sans-serif'],
        code: ['"Spline Sans Mono Variable"', 'ui-monospace', 'Consolas', 'monospace'],
      },
      fontSize: {
        small: ['0.8125rem', '1.25rem'],
        base: ['0.9375rem', '1.4375rem'],
        title: ['1.25rem', '1.625rem'],
        headline: ['2rem', '2.25rem'],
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

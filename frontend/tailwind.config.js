/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        primary: '#E8A24A',
        'on-primary': '#131210',
        'bg-base': '#131210',
        'bg-raised': '#191815',
        'bg-hover': '#25231E',
        'bg-cream': '#E9D2AF',
        'text-primary': '#E9D2AF',
        'text-secondary': '#A69B89',
        'text-ink': '#191815',
        'accent-now': '#E8A24A',
        'accent-hot': '#E5532D',
        'line-subtle': '#38342C',
        'state-success': '#6BAF7A',
        'state-warning': '#E8A24A',
        'state-error': '#E5532D',
      },
      fontFamily: {
        display: ['"Archivo Black"', 'sans-serif'],
        title: ['"Chakra Petch"', 'sans-serif'],
        body: ['"Chakra Petch"', 'sans-serif'],
        mono: ['"Space Mono"', 'monospace'],
      },
    },
  },
  plugins: [],
};

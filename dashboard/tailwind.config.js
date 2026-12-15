/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      colors: {
        obsidian: {
          950: "#05070b",
          900: "#0b0f17",
          850: "#111827",
          800: "#161f2e",
          700: "#1e293b",
        },
      },
    },
  },
  plugins: [],
};

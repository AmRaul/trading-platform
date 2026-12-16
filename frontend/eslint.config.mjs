import nextVitals from 'eslint-config-next/core-web-vitals';

// Правила React Compiler из eslint-plugin-react-hooks 7 (пришли с Next 16) — пока предупреждения:
// они ругаются на старые приёмы (setState в эффекте, ref в рендере), которые работают. Разобрать — TODO/12.
const compilerRules = ['set-state-in-effect', 'refs', 'use-memo', 'purity', 'immutability'];

const config = [
  ...nextVitals,
  { rules: Object.fromEntries(compilerRules.map((r) => [`react-hooks/${r}`, 'warn'])) },
  { ignores: ['.next/**', 'node_modules/**', 'next-env.d.ts'] },
];

export default config;

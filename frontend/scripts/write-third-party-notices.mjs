import { readFile, readdir, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const packages = [
  'react',
  'react-dom',
  'scheduler',
  'motion',
  'framer-motion',
  'motion-dom',
  'motion-utils',
  'lucide-react',
  'tslib',
  'react-resizable-panels',
  'echarts',
  'zrender',
  '@tanstack/react-table',
  'cmdk',
  '@lobehub/icons',
  'sonner',
];
const notices = ['# Third-party notices\n\nRuntime packages included in the local OptiForge Studio UI.\n'];
for (const name of packages) {
  const directory = path.join(frontend, 'node_modules', ...name.split('/'));
  const metadata = JSON.parse(await readFile(path.join(directory, 'package.json'), 'utf8'));
  const files = await readdir(directory);
  const license = files.find((file) => /^licen[cs]e(?:\.(?:md|txt))?$/i.test(file));
  if (!license) throw new Error(`License file missing for ${name}`);
  notices.push(`## ${name} ${metadata.version}\n\n${await readFile(path.join(directory, license), 'utf8')}\n`);
}
await writeFile(
  path.join(frontend, 'THIRD_PARTY_NOTICES.md'),
  [
    ...notices,
    `## stackedlol/ascii-sharks (MIT port in src/studio/ascii-sharks)\n\nMIT License\n\nCopyright (c) 2026 drewdi\n\nPermission is hereby granted, free of charge, to any person obtaining a copy\nof this software and associated documentation files (the "Software"), to deal\nin the Software without restriction, including without limitation the rights\nto use, copy, modify, merge, publish, distribute, sublicense, and/or sell\ncopies of the Software, and to permit persons to whom the Software is\nfurnished to do so, subject to the following conditions:\n\nThe above copyright notice and this permission notice shall be included in all\ncopies or substantial portions of the Software.\n`,
  ].join('\n'),
  'utf8',
);
console.log(`Preserved notices for ${packages.length} runtime packages + stackedlol/ascii-sharks`);

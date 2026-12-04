import React from 'react';
import Workbench from './Workbench.jsx';
import StudioShell from './studio/StudioShell.jsx';

export default function App() {
  const params = new URLSearchParams(window.location.search);
  return params.has('classic') ? <Workbench /> : <StudioShell />;
}

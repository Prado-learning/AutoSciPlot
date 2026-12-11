import { FlaskConical } from "lucide-react";

import ResearchWorkspace from "./ResearchWorkspace";

function App() {
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <FlaskConical size={22} aria-hidden="true" />
          <span>AutoSciPlot</span>
        </div>
      </header>

      <ResearchWorkspace />
    </div>
  );
}

export default App;

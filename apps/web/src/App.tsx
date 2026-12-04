import { useEffect, useState } from "react";
import { Activity, BookOpen, Boxes, ChevronDown, FileSearch, Files, GitBranch, LayoutDashboard, Search, Settings, ShieldCheck, Sparkles, Users } from "lucide-react";

type Page = "Overview" | "Documents" | "Search" | "AI Assistant" | "Knowledge Graph" | "Activity" | "Users & Access" | "Settings";
const pages: { name: Page; icon: typeof LayoutDashboard; group: string }[] = [
  { name: "Overview", icon: LayoutDashboard, group: "WORKSPACE" },
  { name: "Documents", icon: Files, group: "WORKSPACE" },
  { name: "Search", icon: FileSearch, group: "WORKSPACE" },
  { name: "AI Assistant", icon: Sparkles, group: "INTELLIGENCE" },
  { name: "Knowledge Graph", icon: GitBranch, group: "INTELLIGENCE" },
  { name: "Activity", icon: Activity, group: "ADMINISTRATION" },
  { name: "Users & Access", icon: Users, group: "ADMINISTRATION" },
  { name: "Settings", icon: Settings, group: "ADMINISTRATION" },
];
const descriptions: Record<Page, string> = {
  Overview: "A connected view of your organisation's knowledge.",
  Documents: "Upload and organise the files your organisation needs to understand.",
  Search: "Find information across documents with clear source references.",
  "AI Assistant": "Ask connected questions and receive answers grounded in your source material.",
  "Knowledge Graph": "Explore entities, relationships, and the documents that support them.",
  Activity: "Review document processing and important workspace events.",
  "Users & Access": "Manage workspace users and their permissions.",
  Settings: "Configure storage, AI providers, and system preferences.",
};

export default function App() {
  const [page, setPage] = useState<Page>("Overview");
  const [api, setApi] = useState("checking");
  useEffect(() => {
    let active = true;
    fetch(`${import.meta.env.VITE_API_URL ?? "http://localhost:8000"}/api/v1/health`)
      .then((response) => { if (!response.ok) throw new Error("API unavailable"); if (active) setApi("online"); })
      .catch(() => { if (active) setApi("offline"); });
    return () => { active = false; };
  }, []);

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-icon"><Boxes size={22} /></div><div><b>GRAG</b><small>INTELLIGENCE</small></div></div>
        <div className="workspace"><span>W</span><div><b>Workspace</b><small>Private deployment</small></div><ChevronDown size={15} /></div>
        {["WORKSPACE", "INTELLIGENCE", "ADMINISTRATION"].map((group) => (
          <section className="nav-group" key={group}><label>{group}</label>
            {pages.filter((item) => item.group === group).map(({ name, icon: Icon }) => (
              <button key={name} className={page === name ? "nav active" : "nav"} onClick={() => setPage(name)}><Icon size={17} />{name}</button>
            ))}
          </section>
        ))}
        <div className="sidebar-foot"><ShieldCheck size={17} /><span>Private workspace<small>Your data stays in your deployment</small></span></div>
      </aside>
      <main>
        <header><span>Workspace　/　<b>{page}</b></span><span className={`api ${api}`}>● API {api}</span></header>
        <div className="content">
          <div className="eyebrow">PRIVATE DOCUMENT INTELLIGENCE</div>
          <h1>{page === "Overview" ? <>Good work starts with <em>understanding.</em></> : page}</h1>
          <p className="intro">{page === "Overview" ? "Search across your organisation's knowledge, connect information, and find answers hidden between documents." : descriptions[page]}</p>
          {page === "Overview" ? (
            <>
              <div className="hero"><div><span className="eyebrow">YOUR KNOWLEDGE, CONNECTED</span><h2>One question.<br />The whole picture.</h2><p>Bring scattered documents together. Ask complex questions and trace every answer back to its source.</p><button onClick={() => setPage("AI Assistant")}>Explore AI assistant ↗</button></div><div className="hero-graphic"><div className="core"><Boxes size={30} /></div><span className="bubble one"><Files />Documents</span><span className="bubble two"><GitBranch />Relationships</span><span className="bubble three"><Sparkles />Insights</span></div></div>
              <div className="section-title"><div><h3>Your workspace</h3><p>A clear view of the knowledge you have connected.</p></div><button className="link" onClick={() => setPage("Documents")}>View library →</button></div>
              <div className="stats">
                {[[Files, "Documents", "—", "No documents indexed yet"], [GitBranch, "Knowledge entities", "—", "Built from your documents"], [BookOpen, "Collections", "—", "Organise your library"], [Search, "Searches this week", "—", "Usage appears when enabled"]].map(([Icon, label, value, note]: any) => <div className="stat" key={label}><div>{label}<Icon size={17} /></div><strong>{value}</strong><small>{note}</small></div>)}
              </div>
              <div className="lower"><section className="panel"><h3>Start building your knowledge base</h3><p>Three steps from documents to connected intelligence.</p><ol><li><b>Add your documents</b><small>Upload individual files or import a larger library.</small></li><li><b>Connect the dots</b><small>Extract entities and relationships with source provenance.</small></li><li><b>Ask better questions</b><small>Search naturally and explore evidence-backed answers.</small></li></ol></section><section className="panel"><h3>System status</h3><p>Local service connection</p><div className="status-row">Web application <b>Running</b></div><div className="status-row">Backend API <b>{api}</b></div><div className="status-row">Knowledge graph <b>Not configured</b></div><div className="status-row">Document index <b>Not configured</b></div></section></div>
            </>
          ) : <section className="empty"><Sparkles size={24} /><h3>This workspace area is being built</h3><p>{descriptions[page]} This section will be connected to working backend features in the next implementation stages. No sample data is presented as real activity.</p></section>}
          <footer>GRAG Intelligence · Private by design · Connected knowledge</footer>
        </div>
      </main>
    </div>
  );
}

import { ArrowUpRight, ArrowRight, GitFork, X } from "lucide-react";
import { useState } from "react";
import Brand from "./Brand";
import "./LandingPage.css";

export default function LandingPage({ onStart, onDemo }) {
  const [about, setAbout] = useState(false);
  return <main className="landing">
    <div className="landing-art" aria-hidden="true"/>
    <header className="landing-header">
      <Brand onClick={() => setAbout(false)}/>
      <nav aria-label="Main navigation">
        <button onClick={() => setAbout(true)}>About</button>
        <a href="https://github.com/Srinu0725/opspilot" target="_blank" rel="noreferrer">GitHub <ArrowUpRight size={15}/></a>
      </nav>
    </header>
    <section className="landing-hero">
      <p className="hero-eyebrow">Your AI incident response workspace</p>
      <h1>Understand the failure.<br/><span>Know what to do next.</span></h1>
      <p className="hero-description">Investigate metrics, logs and deployments in one place.</p>
      <div className="hero-actions">
        <button className="primary hero-primary" onClick={onStart}>Start investigating <ArrowRight size={22}/></button>
        {onDemo&&<button className="hero-secondary" onClick={onDemo}>Explore demo</button>}
      </div>
    </section>
    {about && <div className="modal-backdrop" onClick={() => setAbout(false)}><section className="modal" role="dialog" aria-modal="true" aria-labelledby="about-title" onClick={e => e.stopPropagation()}><header><h2 id="about-title">About OpsPilot</h2><button className="icon-button" aria-label="Close" onClick={() => setAbout(false)}><X size={20}/></button></header><p>OpsPilot helps engineers investigate incidents using metrics, logs, deployment events and operational runbooks. It provides evidence-backed hypotheses and recommendations, not autonomous production changes.</p><p>This prototype uses local, simulated telemetry.</p><a className="about-link" href="https://github.com/Srinu0725/opspilot" target="_blank" rel="noreferrer"><GitFork size={16}/> View the source repository</a></section></div>}
  </main>;
}

/**
 * Decorative 3D backdrop for the welcome screens.
 *
 * The scene (and with it three.js) is a separate chunk loaded on demand, so the
 * forms paint immediately and the scene fades in once it is ready. If WebGL is
 * missing, the chunk fails to load, or rendering throws, the error boundary
 * reports it and the page keeps its flat gradient look.
 */

import { Component, Suspense, lazy, useState, type ReactNode } from "react";
import type { SceneStage } from "./welcomeSteps";

const WelcomeScene = lazy(() => import("./WelcomeScene"));

let webglSupport: boolean | undefined;

/**
 * Whether a WebGL 2 context can be created here (three.js no longer supports
 * WebGL 1). The answer is cached; the probe context is released at once.
 * Always false outside a browser, so tests and server rendering skip the scene.
 */
export function canUseWebGL(): boolean {
  if (webglSupport !== undefined) return webglSupport;
  webglSupport = probeWebGL();
  return webglSupport;
}

function probeWebGL(): boolean {
  if (typeof document === "undefined" || typeof window === "undefined") return false;
  try {
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("webgl2");
    if (!context) return false;
    context.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

class SceneBoundary extends Component<
  { onError: (error: unknown) => void; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    this.props.onError(error);
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

export function WelcomeBackdrop({
  stage,
  onFail,
}: {
  stage: SceneStage;
  onFail: (error: unknown) => void;
}) {
  const [ready, setReady] = useState(false);
  return (
    <div className={ready ? "welcome-stage is-ready" : "welcome-stage"} aria-hidden="true">
      <SceneBoundary onError={onFail}>
        <Suspense fallback={null}>
          <WelcomeScene stage={stage} onReady={() => setReady(true)} onFail={onFail} />
        </Suspense>
      </SceneBoundary>
    </div>
  );
}

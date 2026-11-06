/**
 * The lazily loaded 3D backdrop. Importing this file pulls in three.js, so it
 * is only ever reached through `React.lazy` in WelcomeBackdrop.
 */

import { useEffect, useRef } from "react";
import type { SceneStage } from "./welcomeSteps";
import { createWelcomeScene, type WelcomeSceneController } from "./welcome3d/createScene";

export default function WelcomeScene({
  stage,
  onReady,
  onFail,
}: {
  stage: SceneStage;
  onReady: () => void;
  onFail: (error: unknown) => void;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const controllerRef = useRef<WelcomeSceneController | null>(null);

  // The scene is created once; later prop changes are pushed into it below.
  const initialStage = useRef(stage);
  const callbacks = useRef({ onReady, onFail });
  callbacks.current = { onReady, onFail };

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    try {
      controllerRef.current = createWelcomeScene(host, {
        stage: initialStage.current,
        onReady: () => callbacks.current.onReady(),
        onFail: (error) => callbacks.current.onFail(error),
      });
    } catch (error) {
      callbacks.current.onFail(error);
      return;
    }
    return () => {
      controllerRef.current?.dispose();
      controllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    controllerRef.current?.setStage(stage);
  }, [stage]);

  return <div ref={hostRef} className="welcome-scene" aria-hidden="true" />;
}

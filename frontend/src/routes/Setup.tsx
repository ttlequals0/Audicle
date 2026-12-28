import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../lib/auth";
import { firstUndoneIndex, SETUP_STATE_KEY, SETUP_STEP_IDS, useSetupState, type SetupState, type SetupStepId } from "../lib/setup";
import PasswordStep from "../components/setup/PasswordStep";
import AiProviderStep from "../components/setup/AiProviderStep";
import VoiceStep from "../components/setup/VoiceStep";
import FeedStep from "../components/setup/FeedStep";
import FeedAccessStep from "../components/setup/FeedAccessStep";
import KeyStep from "../components/setup/KeyStep";
import FinishStep from "../components/setup/FinishStep";

const TITLES: Record<SetupStepId, string> = {
  password: "Admin password",
  ai_provider: "AI provider",
  voice: "Voice",
  feed: "Feed",
  feed_access: "Feed access",
};

function SetupFlow({ state }: { state: SetupState }) {
  const qc = useQueryClient();
  const { refresh } = useAuth();
  const [index, setIndex] = useState(() => firstUndoneIndex(state));
  const headingRef = useRef<HTMLHeadingElement>(null);
  const rowRef = useRef<HTMLOListElement>(null);
  const currentStepRef = useRef<HTMLButtonElement>(null);
  const mounted = useRef(false);
  const [openMode, setOpenMode] = useState(false);
  // Fixed on first render so acknowledging the key does not change the step count.
  const [withKey] = useState(() => state.key_source === "generated" && !state.key_acknowledged);
  const steps: { id: SetupStepId | "key" | "finish"; title: string; done: boolean }[] = [
    ...SETUP_STEP_IDS.map((id) => ({ id, title: TITLES[id], done: state.steps[id] })),
    ...(withKey ? [{ id: "key" as const, title: "Save your encryption key", done: state.key_acknowledged }] : []),
    { id: "finish", title: "All set", done: false },
  ];
  const last = steps.length - 1;
  const current = steps[index];
  const [edges, setEdges] = useState({ start: false, end: false });
  const updateEdges = useCallback(() => {
    const row = rowRef.current;
    if (row) setEdges({ start: row.scrollLeft > 1, end: row.scrollLeft + row.clientWidth < row.scrollWidth - 1 });
  }, []);
  useEffect(() => {
    updateEdges();
    window.addEventListener("resize", updateEdges);
    return () => window.removeEventListener("resize", updateEdges);
  }, [updateEdges]);

  useEffect(() => {
    const row = rowRef.current;
    const step = currentStepRef.current;
    if (!mounted.current) {
      // First render: move only the row, so the page does not jump on load.
      if (row && step) row.scrollLeft = step.offsetLeft - (row.clientWidth - step.offsetWidth) / 2;
    } else {
      headingRef.current?.focus();
      // Optional call: jsdom has no scrollIntoView.
      step?.scrollIntoView?.({ block: "nearest", inline: "center" });
    }
    mounted.current = true;
    updateEdges();
  }, [index, updateEdges]);

  const passwordDone = state.steps.password;
  const unlocked = passwordDone || (openMode && !state.token_required);
  const go = (i: number) => setIndex(Math.max(0, Math.min(last, i)));

  const bodies: Record<(typeof steps)[number]["id"], ReactNode> = {
    password: (
      <PasswordStep
        passwordSet={passwordDone}
        tokenRequired={state.token_required}
        onContinueWithout={() => {
          setOpenMode(true);
          setIndex(1);
        }}
        onChanged={() => {
          refresh();
          qc.invalidateQueries({ queryKey: SETUP_STATE_KEY });
        }}
      />
    ),
    ai_provider: <AiProviderStep />,
    voice: <VoiceStep />,
    feed: <FeedStep />,
    feed_access: <FeedAccessStep cryptoReady={state.crypto_ready} />,
    key: (
      <KeyStep
        passwordSet={passwordDone}
        isMacApp={state.is_mac_app}
        onNext={() => go(index + 1)}
        onRetry={() => qc.invalidateQueries({ queryKey: SETUP_STATE_KEY })}
        onGoToPassword={() => go(0)}
      />
    ),
    finish: <FinishStep />,
  };

  return (
    <div className="card p-6 space-y-4 max-w-md mx-auto mt-4">
      <ol
        ref={rowRef}
        className="step-row relative flex gap-1 overflow-x-auto py-1"
        aria-label="Setup steps"
        data-fade-start={edges.start || undefined}
        data-fade-end={edges.end || undefined}
        onScroll={updateEdges}
      >
        {steps.map(({ id, title, done }, i) => {
          return (
            <li key={id} className="shrink-0">
              <button
                type="button"
                ref={i === index ? currentStepRef : undefined}
                className={`btn-ghost whitespace-nowrap px-2 ${i === index ? "border-accent" : ""}`}
                aria-current={i === index ? "step" : undefined}
                disabled={i !== 0 && !unlocked}
                onClick={() => go(i)}
              >
                {/* One text run: a bare text node loses the space before (done) in an inline-flex button. */}
                <span>
                  {i + 1}. {title}
                  {done && (
                    <>
                      {" "}
                      <span className="text-accent">(done)</span>
                    </>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-black tracking-tight focus-visible:outline-none">
        {current.title}
      </h1>
      {bodies[current.id]}
      <div className="flex flex-wrap items-center gap-2 pt-2">
        {index > 0 && (
          <button type="button" className="btn-ghost" onClick={() => go(index - 1)}>
            Back
          </button>
        )}
        {index > 0 && current.id !== "key" && current.id !== "finish" && (
          <button type="button" className="btn-ghost" onClick={() => go(index + 1)}>
            {current.done ? "Continue" : "Do this later in Settings"}
          </button>
        )}
        {index === 0 && unlocked && (
          <button type="button" className="btn-primary" onClick={() => go(1)}>
            Continue
          </button>
        )}
      </div>
    </div>
  );
}

export default function Setup() {
  const setupQ = useSetupState();
  const { refresh } = useAuth();
  // The shell reads setup_needed from the auth status, so keep it in step with each saved step.
  useEffect(() => {
    if (setupQ.data) refresh();
  }, [setupQ.data, setupQ.dataUpdatedAt, refresh]);
  if (setupQ.isLoading) return <p className="text-sm text-mute">Loading setup...</p>;
  if (setupQ.isError || !setupQ.data) {
    return (
      <p className="text-danger text-sm" role="alert">
        Could not load setup progress.
      </p>
    );
  }
  if (setupQ.data.complete) return <Navigate to="/" replace />;
  return <SetupFlow state={setupQ.data} />;
}

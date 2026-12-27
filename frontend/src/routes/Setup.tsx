import { useEffect, useRef, useState, type ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../lib/auth";
import { firstUndoneIndex, SETUP_STATE_KEY, SETUP_STEP_IDS, useSetupState, type SetupState } from "../lib/setup";
import PasswordStep from "../components/setup/PasswordStep";
import AiProviderStep from "../components/setup/AiProviderStep";
import VoiceStep from "../components/setup/VoiceStep";
import FeedStep from "../components/setup/FeedStep";
import FeedAccessStep from "../components/setup/FeedAccessStep";
import FinishStep from "../components/setup/FinishStep";

const TITLES = ["Admin password", "AI provider", "Voice", "Feed", "Feed access", "All set"];

function SetupFlow({ state }: { state: SetupState }) {
  const qc = useQueryClient();
  const { refresh } = useAuth();
  const [index, setIndex] = useState(() => firstUndoneIndex(state));
  const headingRef = useRef<HTMLHeadingElement>(null);
  const mounted = useRef(false);
  const [openMode, setOpenMode] = useState(false);

  useEffect(() => {
    if (mounted.current) headingRef.current?.focus();
    mounted.current = true;
  }, [index]);

  const last = SETUP_STEP_IDS.length;
  const passwordDone = state.steps.password;
  const unlocked = passwordDone || (openMode && !state.token_required);
  const go = (i: number) => setIndex(Math.max(0, Math.min(last, i)));

  const body: ReactNode =
    index === 0 ? (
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
    ) : index === 1 ? (
      <AiProviderStep />
    ) : index === 2 ? (
      <VoiceStep />
    ) : index === 3 ? (
      <FeedStep />
    ) : index === 4 ? (
      <FeedAccessStep />
    ) : (
      <FinishStep />
    );

  return (
    <div className="card p-6 space-y-4 max-w-md mx-auto mt-4">
      <ol className="flex flex-wrap gap-2" aria-label="Setup steps">
        {TITLES.map((title, i) => {
          const done = i < last && state.steps[SETUP_STEP_IDS[i]];
          return (
            <li key={title}>
              <button
                type="button"
                className={`btn-ghost ${i === index ? "border-accent" : ""}`}
                aria-current={i === index ? "step" : undefined}
                disabled={i !== 0 && !unlocked}
                onClick={() => go(i)}
              >
                {i + 1}. {title}
                {done && (
                  <>
                    {" "}
                    <span className="sr-only">(done)</span>
                    <span aria-hidden="true">ok</span>
                  </>
                )}
              </button>
            </li>
          );
        })}
      </ol>
      <h1 ref={headingRef} tabIndex={-1} className="text-2xl font-black tracking-tight focus-visible:outline-none">
        {TITLES[index]}
      </h1>
      {body}
      <div className="flex flex-wrap items-center gap-2 pt-2">
        {index > 0 && (
          <button type="button" className="btn-ghost" onClick={() => go(index - 1)}>
            Back
          </button>
        )}
        {index > 0 && index < last && (
          <button type="button" className="btn-ghost" onClick={() => go(index + 1)}>
            {state.steps[SETUP_STEP_IDS[index]] ? "Continue" : "Do this later in Settings"}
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

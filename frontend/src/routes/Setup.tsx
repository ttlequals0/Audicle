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
import KeyStep from "../components/setup/KeyStep";
import FinishStep from "../components/setup/FinishStep";

const TITLES = ["Admin password", "AI provider", "Voice", "Feed", "Feed access", "All set"];
const KEY_TITLE = "Save your encryption key";

function SetupFlow({ state }: { state: SetupState }) {
  const qc = useQueryClient();
  const { refresh } = useAuth();
  const [index, setIndex] = useState(() => firstUndoneIndex(state));
  const headingRef = useRef<HTMLHeadingElement>(null);
  const currentStepRef = useRef<HTMLButtonElement>(null);
  const mounted = useRef(false);
  const [openMode, setOpenMode] = useState(false);
  // Fixed on first render so acknowledging the key does not change the step count.
  const [withKey] = useState(() => state.key_source === "generated" && !state.key_acknowledged);
  const titles = withKey ? [...TITLES.slice(0, SETUP_STEP_IDS.length), KEY_TITLE, "All set"] : TITLES;
  const keyIndex = withKey ? SETUP_STEP_IDS.length : -1;

  useEffect(() => {
    if (mounted.current) headingRef.current?.focus();
    mounted.current = true;
    // Optional call: jsdom has no scrollIntoView.
    currentStepRef.current?.scrollIntoView?.({ block: "nearest", inline: "center" });
  }, [index]);

  const last = titles.length - 1;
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
      <FeedAccessStep cryptoReady={state.crypto_ready} />
    ) : index === keyIndex ? (
      <KeyStep
        passwordSet={passwordDone}
        isMacApp={state.is_mac_app}
        onNext={() => go(index + 1)}
        onRetry={() => qc.invalidateQueries({ queryKey: SETUP_STATE_KEY })}
        onGoToPassword={() => go(0)}
      />
    ) : (
      <FinishStep />
    );

  return (
    <div className="card p-6 space-y-4 max-w-md mx-auto mt-4">
      <ol className="flex gap-1 overflow-x-auto py-1" aria-label="Setup steps">
        {titles.map((title, i) => {
          const done = i === keyIndex ? state.key_acknowledged : i < last && state.steps[SETUP_STEP_IDS[i]];
          return (
            <li key={title} className="shrink-0">
              <button
                type="button"
                ref={i === index ? currentStepRef : undefined}
                className={`btn-ghost whitespace-nowrap !px-2 ${i === index ? "border-accent" : ""}`}
                aria-current={i === index ? "step" : undefined}
                disabled={i !== 0 && !unlocked}
                onClick={() => go(i)}
              >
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
        {titles[index]}
      </h1>
      {body}
      <div className="flex flex-wrap items-center gap-2 pt-2">
        {index > 0 && (
          <button type="button" className="btn-ghost" onClick={() => go(index - 1)}>
            Back
          </button>
        )}
        {index > 0 && index < last && index !== keyIndex && (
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

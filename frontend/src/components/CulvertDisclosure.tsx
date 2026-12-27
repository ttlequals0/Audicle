import {
  CULVERT_ACCEPTABLE_USE_URL,
  CULVERT_PRIVACY_URL,
} from "../lib/culvert";

interface Props {
  // The configured relay server is the default one; any other relay is run by someone else.
  official: boolean;
  // The default feed already requires a key; if not, turning Culvert on switches keys on.
  feedKeysOn: boolean;
}

const LINK = "text-accent hover:underline";

// What a person agrees to before Culvert is turned on.
export default function CulvertDisclosure({ official, feedKeysOn }: Props) {
  return (
    <div className="space-y-3 text-sm">
      <ul className="list-disc space-y-1.5 pl-5">
        <li>Your feed address becomes public through the Culvert relay.</li>
        <li>
          Your feeds and audio pass through the relay to reach your podcast app.{" "}
          {official
            ? "The official relay keeps no copy and no record of what you listen to."
            : "This relay is run by someone else, and its operator decides what it keeps."}
        </li>
        <li>This server must stay on. While it is off, remote feeds do not load.</li>
        {!feedKeysOn && (
          <li>Feed keys will be turned on. Local feed URLs gain a key and change once.</li>
        )}
      </ul>
      <p className="text-mute">
        Read the{" "}
        <a href={CULVERT_ACCEPTABLE_USE_URL} target="_blank" rel="noreferrer noopener" className={LINK}>
          acceptable use policy
        </a>{" "}
        and the{" "}
        <a href={CULVERT_PRIVACY_URL} target="_blank" rel="noreferrer noopener" className={LINK}>
          privacy statement
        </a>{" "}
        first.
      </p>
    </div>
  );
}

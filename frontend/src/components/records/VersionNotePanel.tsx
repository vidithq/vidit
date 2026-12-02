import { Button, type ButtonAction } from "@/components/ui/Button";
import { CharCounter } from "@/components/ui/CharCounter";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { VERSION_NOTE_MAX_LEN } from "@/lib/api-constants";

export function VersionNotePanel({
  note,
  setNote,
  publishLabel,
  publishIcon,
  onPublish,
}: {
  note: string;
  setNote: (note: string) => void;
  /** Omitted when the caller holds the publish buttons; Enter still publishes. */
  publishLabel?: string;
  /** The icon of the publish button: the one the button that creates the same object has. */
  publishIcon?: ButtonAction;
  onPublish: () => void;
}) {
  return (
    <>
      <div className="space-y-1.5 px-1">
        <FieldLabel
          label="Version note"
          concept="version_note"
          htmlFor="version_note"
          trailing={<CharCounter length={note.length} max={VERSION_NOTE_MAX_LEN} />}
        />
        <Input
          id="version_note"
          type="text"
          value={note}
          maxLength={VERSION_NOTE_MAX_LEN}
          onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
            e.preventDefault();
            onPublish();
          }}
          placeholder="What changed, and why"
          autoFocus
        />
      </div>
      {publishLabel && publishIcon && (
        <div className="flex justify-end">
          <Button action={publishIcon} variant="primary" onClick={onPublish}>
            {publishLabel}
          </Button>
        </div>
      )}
    </>
  );
}

import { Button } from "@/components/ui/Button";
import { CharCounter } from "@/components/ui/CharCounter";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { VERSION_NOTE_MAX_LEN } from "@/lib/api-constants";

export function VersionNotePanel({
  note,
  setNote,
  saveLabel,
  onSave,
}: {
  note: string;
  setNote: (note: string) => void;
  /** Omitted when the caller holds the save buttons; Enter still saves. */
  saveLabel?: string;
  onSave: () => void;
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
            onSave();
          }}
          placeholder="What changed, and why"
          autoFocus
        />
      </div>
      {saveLabel && (
        <div className="flex justify-end">
          <Button action="save" variant="primary" onClick={onSave}>
            {saveLabel}
          </Button>
        </div>
      )}
    </>
  );
}

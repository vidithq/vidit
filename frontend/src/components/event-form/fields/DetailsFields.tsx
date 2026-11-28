"use client";

import { useState, type Dispatch, type SetStateAction } from "react";

import type { TaxonomyState } from "@/components/event-form/TaxonomyFields";
import { OsaLicenseField, OsaTopicsField } from "@/components/osa/OsaMetadata";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { DateTimeInput } from "@/components/ui/DateTimeInput";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input, Select } from "@/components/ui/Input";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TagPicker } from "@/components/ui/TagPicker";
import { LIST_TILE } from "@/components/ui/form-styles";
import { EVENT_FIELDS, provenanceLabel } from "@/lib/events";
import {
  CONFIDENCE_LABELS,
  newProofPointDraft,
  newTimeDraft,
  OSA_CONFIDENCES,
  PROOF_POINT_ROLE_LABELS,
  PROOF_POINT_ROLES,
  TIME_ROLE_LABELS,
  TIME_ROLES,
  type EventTimeDraft,
  type LocationFootprint,
  type OsaConfidence,
  type ProofPointDraft,
  type ProofPointRole,
  type TimeRole,
} from "@/lib/osaFields";
import { sourceName } from "@/lib/sources";
import { LockedHint } from "./LockedHint";
import { LockedUrl } from "./LockedUrl";

interface DetailsFieldsProps {
  eventDate: string;
  setEventDate: (v: string) => void;
  /** "HH:MM", UTC. */
  eventTime: string;
  setEventTime: (v: string) => void;
  /** A machine detection's provenance, the post it was imported from. Shown read-only (the one
   *  immutable field). */
  detectedFromUrl?: string | null;
  /** The row carries `requested_by`: the link reads "Requested from". */
  openedAsRequest?: boolean;
  /** The two catalogue fetches (`useTaxonomy`) the conflict and tag fields pick from. */
  taxonomy: TaxonomyState;
  selectedTagIds: string[];
  setSelectedTagIds: Dispatch<SetStateAction<string[]>>;
  selectedConflictIds: string[];
  setSelectedConflictIds: Dispatch<SetStateAction<string[]>>;
  /** Flags the conflict a publish misses (red label and outline). */
  conflictInvalid?: boolean;
  extraTimes?: EventTimeDraft[];
  setExtraTimes?: Dispatch<SetStateAction<EventTimeDraft[]>>;
  proofPoints?: ProofPointDraft[];
  setProofPoints?: Dispatch<SetStateAction<ProofPointDraft[]>>;
  topics?: string[];
  setTopics?: Dispatch<SetStateAction<string[]>>;
  license?: string;
  setLicense?: Dispatch<SetStateAction<string>>;
  locationFootprint?: LocationFootprint | null;
  onClearFootprint?: () => void;
  sourceCount?: number;
}

/** The Details card of every event form, in the order of the event page's Details card: when
 *  the event happened, the provenance link of an imported row, then the conflicts and the tags,
 *  under the conflicts' retryable load error, and optional OSA metadata behind a disclosure. */
export function DetailsFields({
  eventDate,
  setEventDate,
  eventTime,
  setEventTime,
  detectedFromUrl,
  openedAsRequest = false,
  taxonomy,
  selectedTagIds,
  setSelectedTagIds,
  selectedConflictIds,
  setSelectedConflictIds,
  conflictInvalid = false,
  extraTimes = [],
  setExtraTimes,
  proofPoints = [],
  setProofPoints,
  topics = [],
  setTopics,
  license = "",
  setLicense,
  locationFootprint = null,
  onClearFootprint,
  sourceCount = 0,
}: DetailsFieldsProps) {
  const showOsa = !!(setExtraTimes || setProofPoints || setTopics || setLicense);
  const [osaOpen, setOsaOpen] = useState(
    () =>
      extraTimes.length > 0 ||
      proofPoints.length > 0 ||
      topics.length > 0 ||
      license.trim() !== "" ||
      locationFootprint !== null,
  );

  const sourceOptions = Array.from({ length: sourceCount }, (_, i) => ({
    index: i,
    label: sourceName(i),
  }));

  return (
    <Card dense>
      {/* One line at every width: two shrinking columns, in the side column and at 320px. */}
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-4">
        {/* Optional: an empty date reads as "Unknown". */}
        <div className="space-y-1.5">
          <FieldLabel {...EVENT_FIELDS.occurred_date} htmlFor="occurred_date" />
          <DateTimeInput
            id="occurred_date"
            type="date"
            value={eventDate}
            onChange={(e) => setEventDate(e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <FieldLabel {...EVENT_FIELDS.occurred_time} htmlFor="occurred_time" />
          <DateTimeInput
            id="occurred_time"
            type="time"
            value={eventTime}
            onChange={(e) => setEventTime(e.target.value)}
          />
        </div>
      </div>

      {/* Always locked and populated, so always the link form. */}
      {detectedFromUrl && (
        <div className="space-y-1.5">
          <FieldLabel
            {...EVENT_FIELDS.detected_from}
            label={provenanceLabel(openedAsRequest)}
            trailing={<LockedHint>provenance, can&apos;t change</LockedHint>}
          />
          <LockedUrl href={detectedFromUrl} />
        </div>
      )}
      {taxonomy.conflictsError && (
        <ErrorNotice
          error={{ ...taxonomy.conflictsError, title: "Couldn't load the Conflict options" }}
          onRetry={taxonomy.reloadConflicts}
        />
      )}
      <TagPicker
        tags={taxonomy.tags}
        setTags={taxonomy.setTags}
        suggestedTags={taxonomy.suggestedTags}
        selectedTagIds={selectedTagIds}
        setSelectedTagIds={setSelectedTagIds}
        conflicts={taxonomy.conflicts}
        suggestedConflicts={taxonomy.suggestedConflicts}
        selectedConflictIds={selectedConflictIds}
        setSelectedConflictIds={setSelectedConflictIds}
        conflictInvalid={conflictInvalid}
      />

      {showOsa && (
        <div className="space-y-4 border-t border-neutral-800 pt-3">
          <SectionEyebrow
            as="h3"
            margin="none"
            title="OSA metadata"
            toggle={{
              open: osaOpen,
              onToggle: () => setOsaOpen((open) => !open),
              controls: "event-osa-metadata",
            }}
          />
          <div id="event-osa-metadata" hidden={!osaOpen} className="space-y-4">
            {setExtraTimes && (
              <div className="space-y-2">
                <FieldLabel label="Additional dates" />
                {extraTimes.map((entry, idx) => (
                  <div key={entry.key} className={`${LIST_TILE} space-y-2`}>
                    <div className="flex items-center gap-2">
                      <Select
                        aria-label={`Additional date ${idx + 1} role`}
                        className="w-28 shrink-0"
                        value={entry.role}
                        onChange={(e) => {
                          const role = e.target.value as TimeRole;
                          setExtraTimes((prev) =>
                            prev.map((row) =>
                              row.key === entry.key
                                ? {
                                    ...row,
                                    role,
                                    sourceIndex:
                                      role === "observed"
                                        ? (row.sourceIndex ?? (sourceCount > 0 ? 0 : null))
                                        : row.sourceIndex,
                                  }
                                : row,
                            ),
                          );
                        }}
                      >
                        {TIME_ROLES.map((role) => (
                          <option key={role} value={role}>
                            {TIME_ROLE_LABELS[role]}
                          </option>
                        ))}
                      </Select>
                      <Input
                        aria-label={`Additional date ${idx + 1} value`}
                        value={entry.value}
                        onChange={(e) =>
                          setExtraTimes((prev) =>
                            prev.map((row) =>
                              row.key === entry.key ? { ...row, value: e.target.value } : row,
                            ),
                          )
                        }
                        placeholder="2026-06-01 or 2026-06-01/2026-06-03"
                      />
                      <RemoveButton
                        label={`Remove additional date ${idx + 1}`}
                        onClick={() =>
                          setExtraTimes((prev) => prev.filter((row) => row.key !== entry.key))
                        }
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <Select
                        aria-label={`Additional date ${idx + 1} confidence`}
                        value={entry.confidence ?? ""}
                        onChange={(e) =>
                          setExtraTimes((prev) =>
                            prev.map((row) =>
                              row.key === entry.key
                                ? {
                                    ...row,
                                    confidence: (e.target.value || null) as OsaConfidence | null,
                                  }
                                : row,
                            ),
                          )
                        }
                      >
                        <option value="">Confidence: not set</option>
                        {OSA_CONFIDENCES.map((c) => (
                          <option key={c} value={c}>
                            {CONFIDENCE_LABELS[c]}
                          </option>
                        ))}
                      </Select>
                      {entry.role === "observed" && sourceOptions.length > 0 && (
                        <Select
                          aria-label={`Additional date ${idx + 1} source`}
                          value={entry.sourceIndex ?? 0}
                          onChange={(e) =>
                            setExtraTimes((prev) =>
                              prev.map((row) =>
                                row.key === entry.key
                                  ? { ...row, sourceIndex: Number(e.target.value) }
                                  : row,
                              ),
                            )
                          }
                        >
                          {sourceOptions.map((s) => (
                            <option key={s.index} value={s.index}>
                              {s.label}
                            </option>
                          ))}
                        </Select>
                      )}
                    </div>
                  </div>
                ))}
                <Button
                  action="add"
                  variant="ghost"
                  onClick={() => setExtraTimes((prev) => [...prev, newTimeDraft()])}
                >
                  Add date
                </Button>
              </div>
            )}

            {setProofPoints && (
              <div className="space-y-2">
                <FieldLabel label="Proof points" />
                {proofPoints.map((point, idx) => (
                  <div key={point.key} className={`${LIST_TILE} space-y-2`}>
                    <div className="flex items-center gap-2">
                      <Select
                        aria-label={`Proof point ${idx + 1} role`}
                        className="w-28 shrink-0"
                        value={point.role}
                        onChange={(e) => {
                          const role = e.target.value as ProofPointRole;
                          setProofPoints((prev) =>
                            prev.map((row) =>
                              row.key === point.key
                                ? {
                                    ...row,
                                    role,
                                    sourceIndex:
                                      role === "camera"
                                        ? (row.sourceIndex ?? (sourceCount > 0 ? 0 : null))
                                        : row.sourceIndex,
                                  }
                                : row,
                            ),
                          );
                        }}
                      >
                        {PROOF_POINT_ROLES.map((role) => (
                          <option key={role} value={role}>
                            {PROOF_POINT_ROLE_LABELS[role]}
                          </option>
                        ))}
                      </Select>
                      <Input
                        aria-label={`Proof point ${idx + 1} label`}
                        value={point.label}
                        onChange={(e) =>
                          setProofPoints((prev) =>
                            prev.map((row) =>
                              row.key === point.key ? { ...row, label: e.target.value } : row,
                            ),
                          )
                        }
                        placeholder="Water tower, bridge"
                      />
                      <RemoveButton
                        label={`Remove proof point ${idx + 1}`}
                        onClick={() =>
                          setProofPoints((prev) => prev.filter((row) => row.key !== point.key))
                        }
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <Input
                        aria-label={`Proof point ${idx + 1} latitude`}
                        inputMode="decimal"
                        value={point.lat}
                        onChange={(e) =>
                          setProofPoints((prev) =>
                            prev.map((row) =>
                              row.key === point.key ? { ...row, lat: e.target.value } : row,
                            ),
                          )
                        }
                        placeholder="Lat"
                      />
                      <Input
                        aria-label={`Proof point ${idx + 1} longitude`}
                        inputMode="decimal"
                        value={point.lng}
                        onChange={(e) =>
                          setProofPoints((prev) =>
                            prev.map((row) =>
                              row.key === point.key ? { ...row, lng: e.target.value } : row,
                            ),
                          )
                        }
                        placeholder="Lng"
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      <Select
                        aria-label={`Proof point ${idx + 1} confidence`}
                        value={point.confidence ?? ""}
                        onChange={(e) =>
                          setProofPoints((prev) =>
                            prev.map((row) =>
                              row.key === point.key
                                ? {
                                    ...row,
                                    confidence: (e.target.value || null) as OsaConfidence | null,
                                  }
                                : row,
                            ),
                          )
                        }
                      >
                        <option value="">Confidence: not set</option>
                        {OSA_CONFIDENCES.map((c) => (
                          <option key={c} value={c}>
                            {CONFIDENCE_LABELS[c]}
                          </option>
                        ))}
                      </Select>
                      {point.role === "camera" && sourceOptions.length > 0 && (
                        <Select
                          aria-label={`Proof point ${idx + 1} source`}
                          value={point.sourceIndex ?? 0}
                          onChange={(e) =>
                            setProofPoints((prev) =>
                              prev.map((row) =>
                                row.key === point.key
                                  ? { ...row, sourceIndex: Number(e.target.value) }
                                  : row,
                              ),
                            )
                          }
                        >
                          {sourceOptions.map((s) => (
                            <option key={s.index} value={s.index}>
                              {s.label}
                            </option>
                          ))}
                        </Select>
                      )}
                    </div>
                  </div>
                ))}
                <Button
                  action="add"
                  variant="ghost"
                  onClick={() => setProofPoints((prev) => [...prev, newProofPointDraft()])}
                >
                  Add proof point
                </Button>
              </div>
            )}

            {setTopics && <OsaTopicsField topics={topics} onChange={setTopics} id="event_topics" />}
            {setLicense && (
              <OsaLicenseField value={license} onChange={setLicense} id="event_license" />
            )}
            {locationFootprint && onClearFootprint && (
              <div className="flex items-center justify-between gap-2 text-xs text-neutral-300">
                <span>Stored footprint ({locationFootprint.type})</span>
                <RemoveButton label="Clear footprint" onClick={onClearFootprint} />
              </div>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}

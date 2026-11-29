import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const authState = vi.hoisted(() => ({
  user: null as { id: string; username: string } | null,
}));
vi.mock("@/contexts/AuthContext", () => ({
  useOptionalAuth: () => ({ user: authState.user }),
}));

const refreshDetections = vi.fn();
vi.mock("@/contexts/DetectionsContext", () => ({
  useDetectionsCount: () => ({ count: 0, refresh: refreshDetections }),
}));

const conflicts = [
  { id: "c1", name: "Russo-Ukrainian war", start_year: 2014, end_year: null, is_ongoing: true, tier: "major" },
  { id: "c2", name: "Sudanese civil war", start_year: 2023, end_year: null, is_ongoing: true, tier: "major" },
];
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: (path: string | null) => ({
    data: path === "/conflicts" ? conflicts : path === "/conflicts/suggested" ? [conflicts[0]] : null,
    error: null,
    loading: false,
    refetch: vi.fn(),
  }),
}));

const importOsaFile = vi.fn();
vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  importOsaFile: (file: File, options?: { conflictId?: string }) => importOsaFile(file, options),
}));

import { plainError } from "@/lib/errors";
import { OsaImportError } from "@/lib/osa";
import { OsaImportCard } from "./OsaImportCard";

beforeEach(() => {
  authState.user = { id: "u1", username: "ana" };
  importOsaFile.mockReset();
  refreshDetections.mockReset();
});

function pickFile(container: HTMLElement, file: File) {
  const input = container.querySelector<HTMLInputElement>('input[type="file"]')!;
  fireEvent.change(input, { target: { files: [file] } });
}

describe("OsaImportCard", () => {
  it("prompts signed-out visitors to sign in", () => {
    authState.user = null;
    render(<OsaImportCard />);

    expect(screen.getByRole("heading", { name: "Import an OSA file" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in to import" })).toHaveAttribute("href", "/login");
  });

  it("rejects unsupported file extensions before submitting", () => {
    const { container } = render(<OsaImportCard />);
    pickFile(container, new File(["hello"], "notes.txt", { type: "text/plain" }));

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Pick an OSA JSON (.osa.json) or package (.osa.zip) file.",
    );
    expect(screen.getByRole("button", { name: "Import OSA file" })).toBeDisabled();
  });

  it("uploads an OSA file with an optional conflict and renders the summary, warnings, and links", async () => {
    importOsaFile.mockResolvedValue({
      events: { created: 2, updated: 1, skipped: 1 },
      cases: { created: 1, updated: 0, skipped: 0 },
      sources: { created: 3, reused: 1 },
      warnings: ["Event e2 landed as detected because it has no proof image."],
    });
    const { container } = render(<OsaImportCard />);

    const file = new File(
      ['{"$schema":"https://open-geolocation.org/osa/schemas/0.4.0/document.schema.json"}'],
      "sample.osa.json",
      { type: "application/json" },
    );
    pickFile(container, file);
    fireEvent.click(screen.getByRole("button", { name: /Add Russo-Ukrainian war/ }));
    fireEvent.click(screen.getByRole("button", { name: "Import OSA file" }));

    await waitFor(() => expect(importOsaFile).toHaveBeenCalledWith(file, { conflictId: "c1" }));
    expect(refreshDetections).toHaveBeenCalledTimes(1);

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Events: 2 created, 1 updated, 1 skipped");
    expect(status).toHaveTextContent("Cases: 1 created");
    expect(status).toHaveTextContent("Sources: 3 created, 1 reused");
    expect(status).toHaveTextContent("Event e2 landed as detected because it has no proof image.");
    expect(screen.getByRole("link", { name: "Review detections" })).toHaveAttribute(
      "href",
      "/profile/ana/detections",
    );
    expect(screen.getByRole("link", { name: "Your profile and cases" })).toHaveAttribute(
      "href",
      "/profile/ana",
    );
  });

  it("renders structured validation errors on 422 invalid_osa_document", async () => {
    importOsaFile.mockRejectedValue(
      new OsaImportError(
        "Missing required property 'events'",
        422,
        "invalid_osa_document",
        false,
        plainError("Missing required property 'events'"),
        [
          { code: "schema", path: "$.events", message: "Missing required property 'events'" },
          { code: "ref", path: "$.events[0].sources[0]", message: "Unknown source id" },
        ],
      ),
    );
    const { container } = render(<OsaImportCard />);

    pickFile(container, new File(["{}"], "broken.osa.json", { type: "application/json" }));
    fireEvent.click(screen.getByRole("button", { name: "Import OSA file" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Missing required property 'events'");
    expect(screen.getByText("Validation errors")).toBeInTheDocument();
    expect(screen.getByText("$.events")).toBeInTheDocument();
    expect(screen.getByText("$.events[0].sources[0]")).toBeInTheDocument();
    expect(screen.getByText(/Unknown source id/)).toBeInTheDocument();
  });
});

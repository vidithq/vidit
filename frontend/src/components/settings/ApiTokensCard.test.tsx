import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiToken, ApiTokenCreated } from "@/lib/apiTokens";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/api", () => ({
  apiFetch: api.apiFetch,
  ApiError: class extends Error {},
  errorMessage: (err: unknown, fallback = "Something went wrong.") =>
    err instanceof Error ? err.message : fallback,
}));

import { ApiTokensCard } from "./ApiTokensCard";

const LAPTOP: ApiToken = {
  id: "t1",
  name: "Laptop",
  prefix: "vdt_9fK2xQ7m",
  created_at: "2026-10-02T10:00:00Z",
  last_used_at: "2026-10-29T08:00:00Z",
};

const CREATED: ApiTokenCreated = {
  id: "t2",
  name: "Field kit",
  prefix: "vdt_Qm41aB2c",
  created_at: "2026-11-04T09:00:00Z",
  last_used_at: null,
  token: "vdt_Qm41aB2cDe3fGh4iJk5lMn6oPq7rSt8uVw9xYz0a",
};

/** The fake API: a list that holds what was minted, until a revoke drops it. */
function serve(initial: ApiToken[]) {
  let held = [...initial];
  api.apiFetch.mockImplementation((path: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      const { token: _secret, ...read } = CREATED;
      held = [read, ...held];
      return Promise.resolve(CREATED);
    }
    if (init?.method === "DELETE") {
      held = held.filter((token) => !path.endsWith(`/${token.id}`));
      return Promise.resolve(undefined);
    }
    return Promise.resolve({ items: held });
  });
}

describe("ApiTokensCard", () => {
  const writeText = vi.fn();

  beforeEach(() => {
    api.apiFetch.mockReset();
    writeText.mockReset().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
  });

  it("lists each token with its prefix and last use", async () => {
    serve([LAPTOP, { ...LAPTOP, id: "t3", name: "Script", last_used_at: null }]);
    render(<ApiTokensCard />);

    expect(await screen.findByText("Laptop")).toBeInTheDocument();
    expect(screen.getAllByText("vdt_9fK2xQ7m")).toHaveLength(2);
    expect(screen.getByText(/Used 29 Oct 2026/)).toBeInTheDocument();
    expect(screen.getByText(/Never used/)).toBeInTheDocument();
  });

  it("creates a token and shows its secret once, with a copy button", async () => {
    serve([LAPTOP]);
    render(<ApiTokensCard />);

    fireEvent.change(await screen.findByLabelText("Token name"), {
      target: { value: " Field kit " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));

    expect(await screen.findByText(CREATED.token)).toBeInTheDocument();
    expect(api.apiFetch).toHaveBeenCalledWith(
      "/auth/tokens",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ name: "Field kit" }) }),
    );
    expect(await screen.findByText("Field kit")).toBeInTheDocument();
    expect(screen.getByLabelText("Token name")).toHaveValue("");

    fireEvent.click(screen.getByRole("button", { name: "Copy the token Field kit" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(CREATED.token));
  });

  it("never shows a secret the list read does not carry", async () => {
    serve([LAPTOP]);
    const { unmount } = render(<ApiTokensCard />);
    fireEvent.change(await screen.findByLabelText("Token name"), {
      target: { value: "Field kit" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByText(CREATED.token)).toBeInTheDocument();

    unmount();
    render(<ApiTokensCard />);
    expect(await screen.findByText("Field kit")).toBeInTheDocument();
    expect(screen.queryByText(CREATED.token)).toBeNull();
  });

  it("flags a blank name instead of creating", async () => {
    serve([]);
    render(<ApiTokensCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Create token" }));
    await waitFor(() => expect(screen.getByLabelText("Token name")).toHaveAttribute("aria-invalid", "true"));
    expect(api.apiFetch).not.toHaveBeenCalledWith(
      "/auth/tokens",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("revokes a token after an in-place confirm", async () => {
    serve([LAPTOP]);
    render(<ApiTokensCard />);

    fireEvent.click(await screen.findByRole("button", { name: "Revoke Laptop" }));
    expect(api.apiFetch).not.toHaveBeenCalledWith("/auth/tokens/t1", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "Confirm revoke Laptop" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith("/auth/tokens/t1", { method: "DELETE" }),
    );
    await waitFor(() => expect(screen.queryByText("Laptop")).toBeNull());
  });

  it("offers Retry on a failed list fetch, and omits Retry on a failed token write", async () => {
    const fault = Object.assign(new Error("Server error"), {
      readable: { title: "Something went wrong", message: "Server error", fields: {} },
    });
    api.apiFetch.mockRejectedValueOnce(fault).mockResolvedValueOnce({ items: [LAPTOP] });
    render(<ApiTokensCard />);

    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Laptop")).toBeInTheDocument();

    api.apiFetch.mockRejectedValueOnce(fault);
    fireEvent.change(screen.getByLabelText("Token name"), { target: { value: "Field kit" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server error");
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });
});

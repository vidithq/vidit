import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useApiResource } from "@/test/apiResourceStub";
import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { navState } from "@/test/navigationStub";

const acceptTerms = vi.fn();
vi.mock("@/lib/terms", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/terms")>()),
  acceptTerms: (version: string) => acceptTerms(version),
}));
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import { TermsDocument } from "./TermsDocument";
import TermsNotice from "./TermsNotice";

const ACCEPT = { name: "Accept the Terms of Service" };

beforeEach(() => {
  acceptTerms.mockReset().mockResolvedValue(userRow());
  authState.user = userRow({ needs_terms_acceptance: true });
  navState.pathname = "/map";
  useApiResource.mockReturnValue({
    data: { version: "1.0", html: "<h2>Rules</h2><p>Be kind.</p>" },
    error: null,
    loading: false,
    refetch: vi.fn(),
  });
});

describe("<TermsNotice>", () => {
  it("links to the terms until the analyst accepts them, except on their page", () => {
    const { rerender } = render(<TermsNotice />);
    expect(screen.getByRole("link", { name: "Terms of Service" })).toHaveAttribute("href", "/terms");

    navState.pathname = "/terms";
    rerender(<TermsNotice />);
    expect(screen.queryByRole("status")).toBeNull();

    navState.pathname = "/map";
    authState.user = userRow();
    rerender(<TermsNotice />);
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("<TermsDocument>", () => {
  it("accepts the version it shows", async () => {
    render(<TermsDocument />);
    expect(screen.getByRole("heading", { name: "Rules" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", ACCEPT));
    await waitFor(() => expect(acceptTerms).toHaveBeenCalledWith("1.0"));
  });

  it("offers nothing to accept to a visitor or once accepted", () => {
    authState.user = null;
    const { rerender } = render(<TermsDocument />);
    expect(screen.queryByRole("button", ACCEPT)).toBeNull();
    authState.user = userRow();
    rerender(<TermsDocument />);
    expect(screen.queryByRole("button", ACCEPT)).toBeNull();
  });
});

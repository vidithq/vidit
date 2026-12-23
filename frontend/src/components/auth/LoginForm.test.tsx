import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { login } from "@/test/authStub";

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

import LoginForm from "./LoginForm";

describe("LoginForm", () => {
  beforeEach(() => {
    login.mockResolvedValue(undefined);
  });

  it("signs in with the two fields", async () => {
    const onSuccess = vi.fn();
    render(<LoginForm onSuccess={onSuccess} />);

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ana@example.test" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(login).toHaveBeenCalledWith("ana@example.test", "pw");
  });

  it("outlines the blank fields and announces them instead of signing in", () => {
    render(<LoginForm onSuccess={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ana@example.test" } });

    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(screen.getByText(/^Fill in the required fields/)).toHaveTextContent("Password");
    expect(screen.getByLabelText("Password")).toBeInvalid();
    expect(screen.getByLabelText("Email")).not.toBeInvalid();
    expect(login).not.toHaveBeenCalled();
  });

  it("refuses a username in the email field and tells the analyst to use their email", () => {
    render(<LoginForm onSuccess={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ana" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });

    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      screen.getByText("Sign in with your email address, not your username."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInvalid();
    expect(login).not.toHaveBeenCalled();
  });
});

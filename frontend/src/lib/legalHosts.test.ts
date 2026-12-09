import { afterEach, describe, expect, it, vi } from "vitest";

import { getLegalHosts, parseLegalHosts } from "./legalHosts";

describe("parseLegalHosts", () => {
  it("returns an empty array when unset or blank", () => {
    expect(parseLegalHosts(undefined)).toEqual([]);
    expect(parseLegalHosts("")).toEqual([]);
    expect(parseLegalHosts("   ")).toEqual([]);
  });

  it("returns an empty array on malformed or non-array JSON", () => {
    expect(parseLegalHosts("{not-json")).toEqual([]);
    expect(parseLegalHosts('{"name":"Host"}')).toEqual([]);
    expect(parseLegalHosts('"text"')).toEqual([]);
  });

  it("parses valid host entries and keeps valid http(s) site URLs", () => {
    const raw = JSON.stringify([
      {
        name: " Example Host ",
        role: " hosts the site. ",
        address: " 1 Main St, Paris ",
        site: " https://host.example.org ",
      },
      {
        name: "Media Store",
        role: "stores the media.",
        address: "2 Cloud Ave, Berlin",
      },
    ]);

    expect(parseLegalHosts(raw)).toEqual([
      {
        name: "Example Host",
        role: "hosts the site.",
        address: "1 Main St, Paris",
        site: "https://host.example.org",
      },
      {
        name: "Media Store",
        role: "stores the media.",
        address: "2 Cloud Ave, Berlin",
      },
    ]);
  });

  it("drops invalid site URLs while keeping valid host fields", () => {
    const raw = JSON.stringify([
      {
        name: "Example Host",
        role: "hosts the API.",
        address: "1 Main St",
        site: "javascript:alert(1)",
      },
      {
        name: "Another Host",
        role: "stores files.",
        address: "2 Main St",
        site: "not a url",
      },
    ]);

    expect(parseLegalHosts(raw)).toEqual([
      { name: "Example Host", role: "hosts the API.", address: "1 Main St" },
      { name: "Another Host", role: "stores files.", address: "2 Main St" },
    ]);
  });

  it("skips entries missing required fields", () => {
    const raw = JSON.stringify([
      null,
      123,
      { name: "Missing address", role: "hosts the site." },
      { name: "   ", role: "hosts the site.", address: "1 Main St" },
      { name: "Valid", role: "hosts the site.", address: "1 Main St" },
    ]);

    expect(parseLegalHosts(raw)).toEqual([
      { name: "Valid", role: "hosts the site.", address: "1 Main St" },
    ]);
  });
});

describe("getLegalHosts", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("reads NEXT_PUBLIC_LEGAL_HOSTS from the environment", () => {
    vi.stubEnv(
      "NEXT_PUBLIC_LEGAL_HOSTS",
      JSON.stringify([
        {
          name: "Example Host",
          role: "hosts the site.",
          address: "1 Main St",
          site: "https://host.example.org",
        },
      ]),
    );

    expect(getLegalHosts()).toEqual([
      {
        name: "Example Host",
        role: "hosts the site.",
        address: "1 Main St",
        site: "https://host.example.org",
      },
    ]);
  });
});

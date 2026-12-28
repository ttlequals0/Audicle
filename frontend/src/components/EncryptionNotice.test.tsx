import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";
import EncryptionNotice from "./EncryptionNotice";
import { SECRET_ENCRYPTION_DOCS_URL, SECRET_ENCRYPTION_LOST_KEY_DOCS_URL } from "../lib/docs";
import type { SecretEncryption } from "../lib/api";

const state = (over: Partial<SecretEncryption> = {}): SecretEncryption => ({
  crypto_ready: true,
  key_source: "env",
  plaintext_secrets: 0,
  unreadable_secrets: 0,
  key_acknowledged: false,
  ...over,
});

afterEach(cleanup);

describe("EncryptionNotice", () => {
  it("renders nothing when the key is ready and every secret is encrypted and readable", () => {
    const { container } = render(<EncryptionNotice encryption={state()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing before the settings load", () => {
    const { container } = render(<EncryptionNotice encryption={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says nothing can be stored when there is no key", () => {
    render(<EncryptionNotice encryption={state({ crypto_ready: false, key_source: "none" })} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/cannot be stored until secret encryption is set up/i);
    expect(alert).toHaveTextContent("AUDICLE_MASTER_PASSPHRASE");
    expect(screen.getByRole("link", { name: "How to set it up" })).toHaveAttribute("href", SECRET_ENCRYPTION_DOCS_URL);
    expect(alert).not.toHaveTextContent(/plain text|cannot be read/);
  });

  it("counts plain text secrets with the server's number", () => {
    render(<EncryptionNotice encryption={state({ plaintext_secrets: 3 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("3 stored secrets are still plain text. They are encrypted at the next start.");
    expect(screen.getByRole("alert")).not.toHaveTextContent(/cannot be stored/);
  });

  it("uses the singular for one plain text secret", () => {
    render(<EncryptionNotice encryption={state({ plaintext_secrets: 1 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("1 stored secret is still plain text. It is encrypted at the next start.");
  });

  it("says a key is still needed for plain text secrets when there is none", () => {
    render(<EncryptionNotice encryption={state({ crypto_ready: false, key_source: "none", plaintext_secrets: 1 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("1 stored secret is still plain text.");
    expect(screen.getByRole("alert")).not.toHaveTextContent(/encrypted at the next start/);
    expect(screen.getByRole("alert")).toHaveTextContent(/cannot be stored until secret encryption is set up/);
    expect(screen.getAllByText(/AUDICLE_MASTER_PASSPHRASE/)).toHaveLength(1);
  });

  it("uses the singular for one unreadable secret", () => {
    render(<EncryptionNotice encryption={state({ unreadable_secrets: 1 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "1 stored secret cannot be read with the current key. Restore the previous passphrase or key file, or enter it again."
    );
  });

  it("counts secrets the current key cannot read", () => {
    render(<EncryptionNotice encryption={state({ unreadable_secrets: 2 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "2 stored secrets cannot be read with the current key. Restore the previous passphrase or key file, or enter them again."
    );
  });

  it("does not tell the operator to set a passphrase when a key is loaded that cannot open a secret", () => {
    render(<EncryptionNotice encryption={state({ unreadable_secrets: 2 })} />);
    const alert = screen.getByRole("alert");
    expect(alert).not.toHaveTextContent(/AUDICLE_MASTER_PASSPHRASE|restart Audicle/);
    expect(screen.queryByRole("link", { name: "How to set it up" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "What losing the key means" })).toHaveAttribute("href", SECRET_ENCRYPTION_LOST_KEY_DOCS_URL);
  });

  it("keeps the set-up hint when there is no key and some secrets are unreadable", () => {
    render(<EncryptionNotice encryption={state({ crypto_ready: false, key_source: "none", unreadable_secrets: 1 })} />);
    expect(screen.getByRole("alert")).toHaveTextContent("AUDICLE_MASTER_PASSPHRASE");
    expect(screen.getByRole("link", { name: "How to set it up" })).toHaveAttribute("href", SECRET_ENCRYPTION_DOCS_URL);
  });

  it.each([
    ["no key", { crypto_ready: false, key_source: "none" as const }, true, ["How to set it up", "Open Admin access"]],
    ["unreadable secrets", { unreadable_secrets: 1 }, false, ["What losing the key means"]],
  ])("styles every link as underlined with a 44 px tap target: %s", (_label, over, unconfirmed, names) => {
    render(
      <MemoryRouter>
        <EncryptionNotice encryption={state(over)} keyUnconfirmed={unconfirmed} />
      </MemoryRouter>
    );
    for (const name of names) {
      const link = screen.getByRole("link", { name });
      expect(link).toHaveClass("underline", "min-h-11", "inline-flex", "items-center");
      expect(link).not.toHaveClass("hover:no-underline");
    }
  });

  it("reminds an operator who has not confirmed the key, with a link that opens Admin access", () => {
    render(
      <MemoryRouter>
        <EncryptionNotice encryption={state({ key_source: "generated" })} keyUnconfirmed />
      </MemoryRouter>
    );
    expect(screen.getByRole("alert")).toHaveTextContent("You have not confirmed that you saved the encryption key.");
    expect(screen.getByRole("link", { name: "Open Admin access" })).toHaveAttribute(
      "href",
      "/settings?category=system&section=admin-access"
    );
  });
});

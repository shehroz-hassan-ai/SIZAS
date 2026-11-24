"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";

type Category = "Feedback" | "Bug / Issue" | "Contact";
type FieldName = "email" | "subject" | "message";
type Values = {
  category: Category;
  name: string;
  email: string;
  subject: string;
  message: string;
};
type FieldErrors = Partial<Record<FieldName, string>>;
type Props = { compact?: boolean };

const feedbackRecipient = "shehroz.hassan.ai@gmail.com";
const initialValues: Values = {
  category: "Feedback",
  name: "",
  email: "",
  subject: "",
  message: "",
};
const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default function ContactFeedback({ compact = false }: Props) {
  const [mounted, setMounted] = useState(false);
  const [closing, setClosing] = useState(false);
  const [status, setStatus] = useState<"editing" | "preparing" | "prepared">("editing");
  const [values, setValues] = useState<Values>(initialValues);
  const [errors, setErrors] = useState<FieldErrors>({});
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const subjectRef = useRef<HTMLInputElement>(null);
  const messageRef = useRef<HTMLTextAreaElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const closingRef = useRef(false);
  const closeTimerRef = useRef<number | null>(null);
  const preparationTimerRef = useRef<number | null>(null);

  const closeDialog = useCallback(() => {
    if (closingRef.current) return;
    closingRef.current = true;
    setClosing(true);
    setStatus("editing");
    setErrors({});
    if (preparationTimerRef.current !== null) {
      window.clearTimeout(preparationTimerRef.current);
      preparationTimerRef.current = null;
    }

    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    if (reducedMotion) {
      setMounted(false);
      setClosing(false);
      closingRef.current = false;
      return;
    }

    closeTimerRef.current = window.setTimeout(() => {
      setMounted(false);
      setClosing(false);
      closingRef.current = false;
      closeTimerRef.current = null;
    }, 180);
  }, []);

  useEffect(() => {
    if (!mounted) return;
    previousFocusRef.current =
      triggerRef.current ??
      (document.activeElement instanceof HTMLElement ? document.activeElement : null);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeDialog();
        return;
      }
      if (event.key !== "Tab") return;

      const focusable = dialogRef.current
        ? Array.from(dialogRef.current.querySelectorAll<HTMLElement>("*")).filter((element) =>
            element.matches(
              'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
            ),
          )
        : [];
      if (!focusable?.length) {
        event.preventDefault();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocusRef.current?.focus();
      previousFocusRef.current = null;
    };
  }, [closeDialog, mounted]);

  useEffect(
    () => () => {
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
      if (preparationTimerRef.current !== null) window.clearTimeout(preparationTimerRef.current);
    },
    [],
  );

  const openDialog = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    closingRef.current = false;
    setClosing(false);
    setMounted(true);
  };

  const updateField = (field: "name" | FieldName, value: string) => {
    setValues((current) => ({ ...current, [field]: value }));
    if (field === "name") return;
    setErrors((current) => {
      if (!current[field]) return current;
      const next = { ...current };
      delete next[field];
      return next;
    });
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextErrors: FieldErrors = {};
    if (values.email.trim() && !emailPattern.test(values.email.trim())) {
      nextErrors.email = "Enter a valid email address.";
    }
    if (values.subject.trim().length < 3) {
      nextErrors.subject = "Add a subject with at least 3 characters.";
    }
    if (values.message.trim().length < 10) {
      nextErrors.message = "Add a message with at least 10 characters.";
    }
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) {
      if (nextErrors.email) emailRef.current?.focus();
      else if (nextErrors.subject) subjectRef.current?.focus();
      else messageRef.current?.focus();
      return;
    }

    setStatus("preparing");
    preparationTimerRef.current = window.setTimeout(() => {
      setStatus("prepared");
      preparationTimerRef.current = null;
    }, 420);
  };

  const handleBackdropMouseDown = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (event.target === event.currentTarget) closeDialog();
  };

  const startAnotherMessage = () => {
    setValues(initialValues);
    setErrors({});
    setStatus("editing");
  };

  const mailtoUrl = `mailto:${feedbackRecipient}?subject=${encodeURIComponent(
    `SIZAS ${values.category}: ${values.subject.trim()}`,
  )}&body=${encodeURIComponent(
    [
      `Category: ${values.category}`,
      `Name: ${values.name.trim() || "Not provided"}`,
      `Reply email: ${values.email.trim() || "Not provided"}`,
      "",
      values.message.trim(),
    ].join("\n"),
  )}`;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className={`contact-trigger${compact ? " contact-trigger-compact" : ""}`}
        aria-haspopup="dialog"
        aria-expanded={mounted}
        onClick={openDialog}
      >
        Contact &amp; Feedback
      </button>
      {mounted && (
        <div
          className={`contact-feedback-backdrop${closing ? " is-closing" : ""}`}
          data-testid="contact-feedback-backdrop"
          onMouseDown={handleBackdropMouseDown}
        >
          <section
            ref={dialogRef}
            className="contact-feedback-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="contact-feedback-title"
            aria-describedby={
              status === "prepared"
                ? "contact-feedback-confirmation-copy"
                : "contact-feedback-note"
            }
          >
            <header className="contact-dialog-header">
              <div>
                <p className="eyebrow">SIZAS STUDIO</p>
                <h2 id="contact-feedback-title">
                  {status === "prepared" ? "Email draft ready" : "Contact & Feedback"}
                </h2>
              </div>
              <button
                ref={closeButtonRef}
                type="button"
                className="contact-dialog-close"
                aria-label="Close Contact & Feedback"
                onClick={closeDialog}
              >
                ×
              </button>
            </header>

            {status === "prepared" ? (
              <div className="contact-confirmation" role="status" aria-live="polite">
                <span className="contact-confirmation-mark" aria-hidden="true">✓</span>
                <p id="contact-feedback-confirmation-copy">
                  Your email draft is ready. Open it in your email app, review it, and send it
                  there. SIZAS does not receive a delivery confirmation.
                </p>
                <div className="contact-dialog-actions">
                  <button className="button button-secondary" type="button" onClick={closeDialog}>
                    Close
                  </button>
                  <a className="button button-primary" href={mailtoUrl}>
                    Open email app
                  </a>
                  <button className="button button-primary" type="button" onClick={startAnotherMessage}>
                    Write another
                  </button>
                </div>
              </div>
            ) : (
              <form className="contact-form" noValidate onSubmit={submit}>
                <label className="contact-field">
                  Category
                  <select
                    value={values.category}
                    disabled={status === "preparing"}
                    onChange={(event) =>
                      setValues((current) => ({
                        ...current,
                        category: event.target.value as Category,
                      }))
                    }
                  >
                    <option>Feedback</option>
                    <option>Bug / Issue</option>
                    <option>Contact</option>
                  </select>
                </label>

                <div className="contact-field-grid">
                  <label className="contact-field">
                    Name <span className="optional-label">Optional</span>
                    <input
                      autoComplete="name"
                      maxLength={120}
                      value={values.name}
                      disabled={status === "preparing"}
                      onChange={(event) => updateField("name", event.target.value)}
                    />
                  </label>
                  <label className="contact-field">
                    Email <span className="optional-label">Optional</span>
                    <input
                      ref={emailRef}
                      type="email"
                      autoComplete="email"
                      maxLength={320}
                      value={values.email}
                      aria-invalid={Boolean(errors.email)}
                      aria-describedby={errors.email ? "contact-email-error" : undefined}
                      disabled={status === "preparing"}
                      onChange={(event) => updateField("email", event.target.value)}
                    />
                    {errors.email && <span className="field-error" id="contact-email-error">{errors.email}</span>}
                  </label>
                </div>

                <label className="contact-field">
                  Subject
                  <input
                    ref={subjectRef}
                    required
                    maxLength={160}
                    value={values.subject}
                    aria-invalid={Boolean(errors.subject)}
                    aria-describedby={errors.subject ? "contact-subject-error" : undefined}
                    disabled={status === "preparing"}
                    onChange={(event) => updateField("subject", event.target.value)}
                  />
                  {errors.subject && <span className="field-error" id="contact-subject-error">{errors.subject}</span>}
                </label>

                <label className="contact-field">
                  Message
                  <textarea
                    ref={messageRef}
                    required
                    minLength={10}
                    maxLength={4000}
                    rows={5}
                    value={values.message}
                    aria-invalid={Boolean(errors.message)}
                    aria-describedby={errors.message ? "contact-message-error" : undefined}
                    disabled={status === "preparing"}
                    onChange={(event) => updateField("message", event.target.value)}
                  />
                  {errors.message && <span className="field-error" id="contact-message-error">{errors.message}</span>}
                </label>

                <p className="contact-preview-note" id="contact-feedback-note">
                  After validation, open the prefilled email draft and send it from your email app.
                </p>
                <div className="contact-dialog-actions">
                  <button className="button button-secondary" type="button" onClick={closeDialog}>
                    Cancel
                  </button>
                  <button className="button button-primary" type="submit" disabled={status === "preparing"}>
                    {status === "preparing" ? (
                      <>
                        <span className="contact-submit-spinner" aria-hidden="true" />
                        Preparing…
                      </>
                    ) : (
                      "Submit message"
                    )}
                  </button>
                </div>
              </form>
            )}
          </section>
        </div>
      )}
    </>
  );
}

"use client";

import { useState, useTransition } from "react";
import { useForm, type FieldErrors } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { PROJECT_QUERY_KEY } from "@/hooks/use-project";
import { projectsApi } from "@/lib/projects-api";
import { projectDetailsSchema, type ProjectDetailsFormData } from "@/lib/validation/project-details-schema";
import type { Project, ProjectDetails } from "@/types/projects";
import { CheckCircle2, XCircle } from "lucide-react";
import { SydLoader } from "@/components/ui/SydLoader";

interface ConstructionDetailsFormProps {
    sessionId: string;
    initialData?: ProjectDetails;
}

const INPUT_CLASS =
    "w-full min-h-11 rounded-xl border border-line bg-canvas px-4 py-3 text-base text-ink font-medium outline-hidden transition-colors focus:border-primary focus:ring-2 focus:ring-ring";

const LABEL_CLASS = "block text-xs font-semibold text-ink-muted";

export default function ConstructionDetailsForm({
    sessionId,
    initialData,
}: ConstructionDetailsFormProps) {
    const queryClient = useQueryClient();
    const [isPending, startTransition] = useTransition();
    const [submitMessage, setSubmitMessage] = useState<{
        type: "success" | "error";
        text: string;
    } | null>(null);

    const {
        register,
        handleSubmit,
        formState: { errors },
        reset,
    } = useForm<ProjectDetailsFormData>({
        resolver: zodResolver(projectDetailsSchema),
        // Not `defaultValues`: the house can be read again while the form is open. The fields the
        // client has not touched follow it, so a save does not write old data over newer data.
        // `reset` below inherits this option, and turns it off.
        resetOptions: { keepDirtyValues: true },
        values: initialData
            ? {
                  id: initialData.id,
                  footage_sqm: initialData.footage_sqm,
                  property_type: initialData.property_type,
                  address: {
                      street: initialData.address.street,
                      city: initialData.address.city,
                      zip: initialData.address.zip,
                  },
                  // None in a chat that took the house from an earlier one: empty until the client writes it.
                  budget_cap: initialData.budget_cap as number,
                  // Not undefined: the library leaves the old text in the field.
                  technical_notes: initialData.technical_notes ?? "",
                  renovation_constraints: initialData.renovation_constraints,
              }
            : {
                  id: sessionId,
                  footage_sqm: undefined as unknown as number,
                  property_type: "apartment" as const,
                  address: {
                      street: "",
                      city: "",
                      zip: "",
                  },
                  budget_cap: undefined as unknown as number,
                  technical_notes: undefined,
                  renovation_constraints: [],
              },
    });

    const onSubmit = (data: ProjectDetailsFormData) => {
        startTransition(async () => {
            try {
                await projectsApi.updateProjectDetails(sessionId, data);
                // "Ripristina Campi" goes back to what is saved; what was written meanwhile stays.
                reset(data, { keepValues: true, keepDirtyValues: false });
                // What the dashboard shows of the house is a cached query, not the page. The saved details
                // go there first: if the house cannot be read again, reopening the form must not start
                // from the old ones.
                queryClient.setQueryData<Project | null>(PROJECT_QUERY_KEY(sessionId), (project) =>
                    project && { ...project, construction_details: { ...data, technical_notes: data.technical_notes } });
                await queryClient.invalidateQueries({ queryKey: PROJECT_QUERY_KEY(sessionId) });
                setSubmitMessage({ type: "success", text: "Dettagli della casa aggiornati." });
                setTimeout(() => setSubmitMessage(null), 5000);
            } catch (error) {
                setSubmitMessage({
                    type: "error",
                    text: error instanceof Error ? error.message : "Si è verificato un errore imprevisto.",
                });
            }
        });
    };

    // The constraints have no field here: their error is shown with the outcome of the save.
    const onInvalid = (invalid: FieldErrors<ProjectDetailsFormData>) => {
        setSubmitMessage(
            invalid.renovation_constraints
                ? { type: "error", text: "I vincoli già salvati superano i limiti. Contatta l'assistenza per aggiornarli." }
                : null
        );
    };

    return (
        <div className="w-full rounded-2xl border border-line bg-surface p-5 md:p-6">
            <div className="mb-6">
                <h2 className="font-serif text-xl font-bold text-ink">Dettagli della Casa</h2>
                <p className="mt-1 text-sm leading-relaxed text-ink-muted">
                    Questi dettagli tecnici permettono al sistema AI di preparare preventivi accurati e suggerimenti su misura per il tuo spazio reale.
                </p>
            </div>

            <form onSubmit={handleSubmit(onSubmit, onInvalid)} data-vaul-no-drag="" className="space-y-6">
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                    {/* Property Type */}
                    <div className="space-y-1.5">
                        <label htmlFor="property_type" className={LABEL_CLASS}>
                            Tipo di Immobile *
                        </label>
                        <select {...register("property_type")} id="property_type" className={INPUT_CLASS}>
                            <option value="apartment">Appartamento</option>
                            <option value="villa">Villa</option>
                            <option value="commercial">Locale Commerciale</option>
                        </select>
                        {errors.property_type && (
                            <p className="text-xs font-medium text-danger-ink">
                                {errors.property_type.message}
                            </p>
                        )}
                    </div>

                    {/* Square Footage */}
                    <div className="space-y-1.5">
                        <label htmlFor="footage_sqm" className={LABEL_CLASS}>
                            Metratura (m²) *
                        </label>
                        <div className="relative">
                            <input
                                {...register("footage_sqm", { valueAsNumber: true })}
                                type="number"
                                id="footage_sqm"
                                step="0.01"
                                className={`${INPUT_CLASS} pr-12 tabular-nums`}
                                placeholder="es. 120"
                            />
                            <span
                                aria-hidden="true"
                                className="pointer-events-none absolute right-4 top-1/2 -translate-y-1/2 text-xs font-semibold text-ink-muted"
                            >
                                m²
                            </span>
                        </div>
                        {errors.footage_sqm && (
                            <p className="text-xs font-medium text-danger-ink">
                                {errors.footage_sqm.message}
                            </p>
                        )}
                    </div>
                </div>

                {/* Address Section */}
                <div className="space-y-4 border-t border-line pt-5">
                    <h3 className="font-serif text-base font-semibold text-ink">Indirizzo della casa</h3>

                    <div className="space-y-1.5">
                        <label htmlFor="address_street" className={LABEL_CLASS}>
                            Indirizzo e Civico *
                        </label>
                        <input
                            {...register("address.street")}
                            type="text"
                            id="address_street"
                            className={INPUT_CLASS}
                            placeholder="es. Via Alessandro Manzoni 15"
                        />
                        {errors.address?.street && (
                            <p className="text-xs font-medium text-danger-ink">
                                {errors.address.street.message}
                            </p>
                        )}
                    </div>

                    <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                        <div className="space-y-1.5">
                            <label htmlFor="address_city" className={LABEL_CLASS}>
                                Città *
                            </label>
                            <input
                                {...register("address.city")}
                                type="text"
                                id="address_city"
                                className={INPUT_CLASS}
                                placeholder="es. Milano"
                            />
                            {errors.address?.city && (
                                <p className="text-xs font-medium text-danger-ink">
                                    {errors.address.city.message}
                                </p>
                            )}
                        </div>

                        <div className="space-y-1.5">
                            <label htmlFor="address_zip" className={LABEL_CLASS}>
                                CAP *
                            </label>
                            <input
                                {...register("address.zip")}
                                type="text"
                                id="address_zip"
                                className={`${INPUT_CLASS} tabular-nums`}
                                placeholder="es. 20121"
                            />
                            {errors.address?.zip && (
                                <p className="text-xs font-medium text-danger-ink">
                                    {errors.address.zip.message}
                                </p>
                            )}
                        </div>
                    </div>
                </div>

                {/* Budget Cap */}
                <div className="space-y-1.5 border-t border-line pt-5">
                    <label htmlFor="budget_cap" className={LABEL_CLASS}>
                        Budget di Riferimento (€) *
                    </label>
                    <input
                        {...register("budget_cap", { valueAsNumber: true })}
                        type="number"
                        id="budget_cap"
                        step="100"
                        className={`${INPUT_CLASS} font-semibold text-primary-ink tabular-nums`}
                        placeholder="es. 75.000"
                    />
                    {errors.budget_cap && (
                        <p className="text-xs font-medium text-danger-ink">
                            {errors.budget_cap.message}
                        </p>
                    )}
                </div>

                {/* Technical Notes */}
                <div className="space-y-1.5">
                    <label htmlFor="technical_notes" className={LABEL_CLASS}>
                        Vincoli e Note Architettoniche
                    </label>
                    <textarea
                        {...register("technical_notes")}
                        id="technical_notes"
                        rows={4}
                        className={`${INPUT_CLASS} resize-none`}
                        placeholder="es. Parete portante abbattibile con trave HEB140, riscaldamento a pavimento esistente..."
                    />
                    {errors.technical_notes && (
                        <p className="text-xs font-medium text-danger-ink">
                            {errors.technical_notes.message}
                        </p>
                    )}
                </div>

                {/* Submit Message */}
                {submitMessage && (
                    <div
                        role="status"
                        className={`flex items-center gap-3 rounded-xl border p-4 ${
                            submitMessage.type === "success"
                                ? "border-success/30 bg-success-subtle text-success-ink"
                                : "border-danger/30 bg-danger-subtle text-danger-ink"
                        }`}
                    >
                        {submitMessage.type === "success" ? (
                            <CheckCircle2 aria-hidden="true" className="size-5 shrink-0" />
                        ) : (
                            <XCircle aria-hidden="true" className="size-5 shrink-0" />
                        )}
                        <p className="text-sm font-medium">{submitMessage.text}</p>
                    </div>
                )}

                {/* Submit Buttons */}
                <div className="flex flex-col-reverse gap-3 border-t border-line pt-5 sm:flex-row sm:justify-end">
                    <button
                        type="button"
                        onClick={() => reset(undefined, { keepDirtyValues: false })}
                        disabled={isPending}
                        className="min-h-11 cursor-pointer select-none rounded-xl border border-line bg-surface px-5 text-sm font-semibold text-ink-muted transition-colors hover:bg-surface-muted hover:text-ink disabled:cursor-not-allowed disabled:opacity-50 touch-manipulation"
                    >
                        Ripristina Campi
                    </button>
                    <button
                        type="submit"
                        disabled={isPending}
                        className="inline-flex min-h-11 cursor-pointer select-none items-center justify-center gap-2 rounded-xl bg-primary px-6 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 touch-manipulation"
                    >
                        {isPending ? (
                            <>
                                <SydLoader size="sm" />
                                Archiviazione...
                            </>
                        ) : (
                            "Salva Configurazione"
                        )}
                    </button>
                </div>
            </form>
        </div>
    );
}

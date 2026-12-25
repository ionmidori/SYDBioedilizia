import { z } from "zod";

/**
 * Zod schemas for project construction details validation.
 * Shared between client components and server actions.
 */

export const addressSchema = z.object({
    street: z.string().min(1, "Street address is required").max(200),
    city: z.string().min(1, "City is required").max(100),
    zip: z.string().min(1, "Postal code is required").max(20),
});

/**
 * The details as the API returns them (`ProjectDetails` in models/project.py). Without the
 * size limits of the form: details saved before them stay readable. No budget in a chat that took
 * the house data from the one before.
 */
export const savedProjectDetailsSchema = z.object({
    id: z.string().min(1, "Project ID is required"),
    footage_sqm: z.number({ error: "Inserisci la metratura" }).positive("La metratura deve essere maggiore di zero").max(100000),
    property_type: z.enum(["apartment", "villa", "commercial"]),
    address: addressSchema,
    budget_cap: z.number().positive("Il budget deve essere maggiore di zero").nullish().transform((val) => val ?? undefined),
    technical_notes: z.string().max(1000).nullish().transform((val) => val ?? undefined),
    renovation_constraints: z.array(z.string()),
});

/**
 * The details the form sends.
 * Golden Sync: same limits as `ProjectDetailsUpdate` (models/project.py).
 */
export const projectDetailsSchema = savedProjectDetailsSchema.extend({
    id: z.string().min(1, "Project ID is required").max(128, "Identificativo del progetto non valido"),
    budget_cap: z.number({ error: "Inserisci il budget" })
        .positive("Il budget deve essere maggiore di zero")
        .max(100_000_000, "Il budget può arrivare a 100 milioni di euro"),
    technical_notes: z.string().max(1000).optional(),
    renovation_constraints: z
        .array(z.string().max(200, "Ogni vincolo può avere al massimo 200 caratteri"))
        .max(50, "Puoi indicare al massimo 50 vincoli"),
});

export type ProjectDetailsFormData = z.infer<typeof projectDetailsSchema>;

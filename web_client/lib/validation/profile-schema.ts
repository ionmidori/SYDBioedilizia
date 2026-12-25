import { z } from "zod";

/**
 * Profile Update Schema
 * Validates user profile updates with strict type checking
 */
export const profileUpdateSchema = z.object({
    displayName: z
        .string()
        .trim()
        .min(2, "Il nome deve contenere almeno 2 caratteri")
        .max(50, "Il nome non può superare i 50 caratteri")
        .regex(/^[\p{L}\p{M}\s'.’\-]+$/u, "Il nome può contenere solo lettere, spazi, apostrofi e trattini")
        .optional(),

    photoURL: z
        .string()
        .url("URL foto non valido")
        .optional(),
});

// Type exports for TypeScript
export type ProfileUpdateData = z.infer<typeof profileUpdateSchema>;

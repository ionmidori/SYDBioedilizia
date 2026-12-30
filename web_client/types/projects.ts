import { z } from 'zod';
import { projectDetailsSchema, savedProjectDetailsSchema, addressSchema } from '../lib/validation/project-details-schema';
import { projectSchema } from '../lib/validation/project-schema';

export const projectStatusSchema = z.enum(['draft', 'analyzing', 'quoted', 'rendering', 'completed']);
export type ProjectStatus = z.infer<typeof projectStatusSchema>;

export const propertyTypeSchema = z.enum(['apartment', 'villa', 'commercial']);
export type PropertyType = z.infer<typeof propertyTypeSchema>;

export type Address = z.infer<typeof addressSchema>;

export type ProjectDetails = z.infer<typeof savedProjectDetailsSchema>;

/** Body of PATCH /api/projects/{id}/details. */
export type ProjectDetailsUpdate = z.infer<typeof projectDetailsSchema>;

export type Project = z.infer<typeof projectSchema>;

import { useQuery } from '@tanstack/react-query';
import { projectsApi } from '@/lib/projects-api';
import { Project } from '@/types/projects';

export const PROJECT_QUERY_KEY = (id: string) => ['project', id] as const;

export function useProject(id: string) {
  return useQuery<Project | null>({
    queryKey: PROJECT_QUERY_KEY(id),
    queryFn: () => projectsApi.getProject(id),
    enabled: !!id, // Only fetch if ID is present
    // 5 minutes; a missing project is asked again at the next mount, it may exist by then.
    staleTime: (query) => (query.state.data === null ? 0 : 5 * 60 * 1000),
    retry: 1,
  });
}

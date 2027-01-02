import { DataTable, type TableColumn } from "../../components/TableControls";
import { Button, Skeleton } from "../../components/ui";

export function Pending({
  error,
  retry,
  waiting,
}: {
  error: string;
  retry: () => void;
  waiting?: string;
}) {
  return error ? (
    <div role="alert" className="flex flex-wrap items-center gap-2 text-danger">
      {error}
      <Button variant="plain" onClick={retry}>
        Try again
      </Button>
    </div>
  ) : waiting ? (
    <p role="status" className="text-sm text-ink-muted">
      {waiting}
    </p>
  ) : (
    <Skeleton className="h-24" />
  );
}

export function ReadList<T>({
  rows,
  id,
  columns,
  empty,
}: {
  rows: T[];
  id: (row: T) => string;
  columns: TableColumn<T>[];
  empty: string;
}) {
  return (
    <DataTable
      bare
      selectable={false}
      rows={rows}
      id={id}
      columns={columns}
      empty={empty}
      selected={new Set()}
      onSelected={() => {}}
      sort=""
      direction="asc"
      onSort={() => {}}
    />
  );
}

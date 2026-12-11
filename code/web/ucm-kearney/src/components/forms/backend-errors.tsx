interface BackendErrorsProps {
    message: string | null;
    name: string;
    status: string | null;
  }
  
  export function BackendErrors( { error }: { readonly error: BackendErrorsProps }) {
    if (!error?.message) return null;
    return <div className="text-red-500 text-md italic py-2">{error.message}</div>;
  }
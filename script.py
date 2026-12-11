import pandas as pd


def main(
    file_path: str,
    model_col: str = "MODELO_ITV",
    target_col: str = "CONSUMO_WH_KM_ITV",
    por_cada_modelo: bool = True,
):
    df = pd.read_excel(file_path)

    for col in (model_col, target_col):
        if col not in df.columns:
            raise KeyError(f"Falta la columna '{col}'. Columnas disponibles: {df.columns.tolist()}")

    n_unicos_por_modelo = df.groupby(model_col, dropna=False)[target_col].nunique()

    if por_cada_modelo:
        for modelo, n in n_unicos_por_modelo.items():
            estado = "son unicos" if n <= 1 else "no son unicos"
            print(f"{modelo}: {estado}")
    else:
        # Resumen global de todo el dataset
        estado_global = "son unicos" if (n_unicos_por_modelo <= 1).all() else "no son unicos"
        print(estado_global)
    cambian_numero = (n_unicos_por_modelo > 1).sum()
    print(f"Modelos que cambian: {cambian_numero}")
    print(f"Modelos totales: {len(n_unicos_por_modelo)}")

if __name__ == "__main__":
    from pathlib import Path
    import pandas as pd

    DATA_DIR = Path(
        r"C:\Users\34690\OneDrive\Documentos\ADRIÁN_OJEDA_NÚÑEZ_MASTER\Data_Engeniering\car_db_integration\data"
    )

    total_rows = 0

    print("=" * 75)
    print(f"{'ARCHIVO':45} {'FILAS':>12} {'COLUMNAS':>12}")
    print("=" * 75)

    for file_path in sorted(DATA_DIR.glob("*.xlsx")):
        df = pd.read_excel(file_path)

        rows, columns = df.shape
        total_rows += rows

        print(f"{file_path.name:45} {rows:12,} {columns:12,}")

    print("=" * 75)
    print(f"{'TOTAL':45} {total_rows:12,}")
    print("=" * 75)
    
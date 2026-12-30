import joblib
import mlflow.pyfunc
import polars as pl

from aerosentinel.forecast.models import predict


class ForecastModel(mlflow.pyfunc.PythonModel):
    def __init__(self, algorithm: str, stations: list[str]):
        self.algorithm = algorithm
        self.stations = stations

    def load_context(self, context):
        self.estimator = joblib.load(context.artifacts["estimator"])

    def predict(self, context, model_input, params=None):
        frame = pl.DataFrame(model_input.to_dict(orient="list"))
        return predict(self.algorithm, self.estimator, frame, self.stations)
